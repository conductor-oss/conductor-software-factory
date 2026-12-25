package example.auth;

import java.nio.charset.StandardCharsets;
import java.nio.file.FileAlreadyExistsException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.attribute.PosixFilePermissions;
import java.security.*;
import java.sql.*;
import java.time.Instant;
import java.util.*;

public final class Store {
  private static final SecureRandom RANDOM = new SecureRandom();
  private final String database;

  public record KeyInfo(String id, String scope, long expires) {}

  record Attempt(String nonce, String verifier) {}

  public Store(Path file) throws Exception {
    if (file.getFileSystem().supportedFileAttributeViews().contains("posix")) {
      try {
        Files.createFile(
            file,
            PosixFilePermissions.asFileAttribute(PosixFilePermissions.fromString("rw-------")));
      } catch (FileAlreadyExistsException existing) {
        /* Preserve the operator's file. */
      }
    }
    database = "jdbc:sqlite:" + file.toAbsolutePath();
    try (var input = Store.class.getResourceAsStream("schema.sql");
        var connection = connect();
        var statement = connection.createStatement()) {
      for (var sql :
          new String(Objects.requireNonNull(input).readAllBytes(), StandardCharsets.UTF_8)
              .split(";")) if (!sql.isBlank()) statement.execute(sql);
    }
  }

  private Connection connect() throws SQLException {
    return DriverManager.getConnection(database);
  }

  static String random() {
    byte[] bits = new byte[32];
    RANDOM.nextBytes(bits);
    return Base64.getUrlEncoder().withoutPadding().encodeToString(bits);
  }

  private static String digest(String value) {
    try {
      return HexFormat.of()
          .formatHex(
              MessageDigest.getInstance("SHA-256").digest(value.getBytes(StandardCharsets.UTF_8)));
    } catch (NoSuchAlgorithmException impossible) {
      throw new AssertionError(impossible);
    }
  }

  private PreparedStatement prepare(Connection connection, String sql, Object... params)
      throws SQLException {
    var statement = connection.prepareStatement(sql);
    for (int index = 0; index < params.length; index++)
      statement.setObject(index + 1, params[index]);
    return statement;
  }

  private int update(String sql, Object... params) throws SQLException {
    try (var connection = connect();
        var statement = prepare(connection, sql, params)) {
      return statement.executeUpdate();
    }
  }

  public String issue(String owner, String scope, long expires) throws SQLException {
    if (owner == null
        || owner.isEmpty()
        || scope == null
        || scope.isEmpty()
        || expires <= Instant.now().getEpochSecond())
      throw new IllegalArgumentException("Owner, scope and future expiry required");
    String key = "ak_" + random();
    update("INSERT INTO auth_keys VALUES (?,?,?,?)", digest(key), owner, scope, expires);
    return key;
  }

  public List<KeyInfo> keys(String owner) throws SQLException {
    try (var connection = connect();
        var statement =
            prepare(
                connection,
                "SELECT id,scope,expires FROM auth_keys WHERE owner=? ORDER BY id",
                owner);
        var rows = statement.executeQuery()) {
      var keys = new ArrayList<KeyInfo>();
      while (rows.next())
        keys.add(new KeyInfo(rows.getString(1), rows.getString(2), rows.getLong(3)));
      return keys;
    }
  }

  public boolean revoke(String owner, String id) throws SQLException {
    return update("DELETE FROM auth_keys WHERE owner=? AND id=?", owner, id) == 1;
  }

  public Optional<String> authenticate(String key, String scope) throws SQLException {
    if (key == null || key.length() != 46 || !key.startsWith("ak_")) return Optional.empty();
    try (var connection = connect();
        var statement =
            prepare(
                connection,
                "SELECT owner FROM auth_keys WHERE id=? AND scope=? AND expires>unixepoch()",
                digest(key),
                scope);
        var rows = statement.executeQuery()) {
      return rows.next() ? Optional.of(rows.getString(1)) : Optional.empty();
    }
  }

  void remember(String binding, String state, String nonce, String verifier) throws SQLException {
    update("DELETE FROM auth_attempts WHERE expires<=unixepoch()");
    update(
        "INSERT INTO auth_attempts VALUES (?,?,?,?,unixepoch()+600)",
        digest(binding),
        state,
        nonce,
        verifier);
  }

  Attempt consume(String binding, String state) throws SQLException {
    try (var connection = connect();
        var statement =
            prepare(
                connection,
                "DELETE FROM auth_attempts WHERE binding=? AND state=? AND expires>unixepoch()"
                    + " RETURNING nonce,verifier",
                digest(binding),
                state);
        var rows = statement.executeQuery()) {
      if (!rows.next()) throw new SecurityException("Invalid login attempt");
      return new Attempt(rows.getString(1), rows.getString(2));
    }
  }
}

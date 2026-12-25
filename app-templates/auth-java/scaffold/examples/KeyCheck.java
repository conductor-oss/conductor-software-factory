import example.auth.Store;
import java.nio.file.Files;
import java.time.Instant;

class KeyCheck {
  public static void main(String[] args) throws Exception {
    var database = Files.createTempFile("auth-test-", ".db");
    try {
      var store = new Store(database);
      var key =
          store.issue("inventory", "notes:read", Instant.now().plusSeconds(3600).getEpochSecond());
      var reopened = new Store(database);
      var id = reopened.keys("inventory").getFirst().id();
      if (reopened.revoke("other", id)
          || !reopened.authenticate(key, "notes:read").orElseThrow().equals("inventory")
          || reopened.authenticate(key, "notes:write").isPresent()
          || !reopened.revoke("inventory", id)
          || reopened.authenticate(key, "notes:read").isPresent())
        throw new AssertionError("Key lifecycle failed");
    } finally {
      Files.delete(database);
    }
  }
}

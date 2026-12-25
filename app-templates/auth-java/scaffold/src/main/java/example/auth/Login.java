package example.auth;

import com.nimbusds.jose.JWSAlgorithm;
import com.nimbusds.oauth2.sdk.*;
import com.nimbusds.oauth2.sdk.auth.*;
import com.nimbusds.oauth2.sdk.id.*;
import com.nimbusds.oauth2.sdk.pkce.*;
import com.nimbusds.openid.connect.sdk.*;
import com.nimbusds.openid.connect.sdk.op.OIDCProviderMetadata;
import com.nimbusds.openid.connect.sdk.validators.IDTokenValidator;
import java.net.URI;

public final class Login {
  public record Start(URI url, String binding) {}

  public record Identity(String issuer, String subject) {}

  private final Store store;
  private final OIDCProviderMetadata provider;
  private final IDTokenValidator validator;
  private final ClientID client;
  private final ClientSecretBasic auth;
  private final URI redirect;

  private static URI https(URI url) {
    if (!"https".equals(url.getScheme())
        || url.getHost() == null
        || url.getUserInfo() != null
        || url.getFragment() != null) throw new IllegalArgumentException("Expected HTTPS URL");
    return url;
  }

  public Login(Store store, String issuer, String clientId, String secret, String redirectUri)
      throws Exception {
    this.store = store;
    redirect = https(URI.create(redirectUri));
    if (https(URI.create(issuer)).getQuery() != null
        || redirect.getQuery() != null
        || clientId.isEmpty()
        || secret.isEmpty())
      throw new IllegalArgumentException("Invalid relying party configuration");
    client = new ClientID(clientId);
    auth = new ClientSecretBasic(client, new Secret(secret));
    provider = OIDCProviderMetadata.resolve(new Issuer(issuer));
    if (!issuer.equals(provider.getIssuer().getValue()))
      throw new SecurityException("Issuer mismatch");
    https(provider.getAuthorizationEndpointURI());
    https(provider.getTokenEndpointURI());
    validator =
        new IDTokenValidator(
            provider.getIssuer(),
            client,
            JWSAlgorithm.RS256,
            https(provider.getJWKSetURI()).toURL());
  }

  public Start begin() throws Exception {
    var binding = Store.random();
    var state = new State(Store.random());
    var nonce = new Nonce(Store.random());
    var verifier = new CodeVerifier();
    var request =
        new AuthenticationRequest.Builder(
                new ResponseType("code"), new Scope("openid"), client, redirect)
            .endpointURI(provider.getAuthorizationEndpointURI())
            .state(state)
            .nonce(nonce)
            .codeChallenge(verifier, CodeChallengeMethod.S256)
            .build();
    store.remember(binding, state.getValue(), nonce.getValue(), verifier.getValue());
    return new Start(request.toURI(), binding);
  }

  public Identity finish(String binding, String state, String code) throws Exception {
    var attempt = store.consume(binding, state);
    var grant =
        new AuthorizationCodeGrant(
            new AuthorizationCode(code), redirect, new CodeVerifier(attempt.verifier()));
    var request = new TokenRequest(provider.getTokenEndpointURI(), auth, grant).toHTTPRequest();
    request.setFollowRedirects(false);
    var response = OIDCTokenResponseParser.parse(request.send());
    if (!(response instanceof OIDCTokenResponse success))
      throw new SecurityException("Authorization code exchange failed");
    var claims =
        validator.validate(success.getOIDCTokens().getIDToken(), new Nonce(attempt.nonce()));
    if (claims.getSubject() == null
        || claims.getIssueTime() == null
        || claims.getIssueTime().toInstant().isAfter(java.time.Instant.now().plusSeconds(60))
        || claims.getSubject().getValue().isEmpty()
        || ((claims.getAudience().size() > 1 || claims.getAuthorizedParty() != null)
            && !client.getValue().equals(claims.getStringClaim("azp"))))
      throw new SecurityException("Invalid identity");
    return new Identity(provider.getIssuer().getValue(), claims.getSubject().getValue());
  }
}

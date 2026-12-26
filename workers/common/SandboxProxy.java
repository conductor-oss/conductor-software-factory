import java.net.Authenticator;
import java.net.PasswordAuthentication;
import java.net.URI;

/** Java ignores HTTPS_PROXY. Use only the sandbox's loopback proxy, never origin authentication. */
public final class SandboxProxy extends Authenticator {
    private final URI proxy;

    private SandboxProxy(URI proxy) {
        this.proxy = proxy;
    }

    public static void premain(String args) {
        String url = System.getenv("HTTPS_PROXY");
        if (url == null || !url.startsWith("http://")) return;
        URI proxy;
        try {
            proxy = URI.create(url);
        } catch (IllegalArgumentException ignored) {
            return;
        }
        if (!"127.0.0.1".equals(proxy.getHost()) || proxy.getPort() <= 0) return;
        for (String protocol : new String[]{"https", "http"}) {
            System.setProperty(protocol + ".proxyHost", proxy.getHost());
            System.setProperty(protocol + ".proxyPort", Integer.toString(proxy.getPort()));
        }
        if (proxy.getUserInfo() != null) {
            System.setProperty("jdk.http.auth.tunneling.disabledSchemes", "");
            Authenticator.setDefault(new SandboxProxy(proxy));
        }
    }

    @Override protected PasswordAuthentication getPasswordAuthentication() {
        if (getRequestorType() != RequestorType.PROXY || proxy.getPort() != getRequestingPort()
                || !proxy.getHost().equals(getRequestingHost())) return null;
        String[] credentials = proxy.getUserInfo().split(":", 2);
        return credentials.length == 2 ? new PasswordAuthentication(credentials[0], credentials[1].toCharArray()) : null;
    }
}

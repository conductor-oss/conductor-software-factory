import example.auth.*;
import java.nio.file.Path;
import java.util.Scanner;

class Driver {
  public static void main(String[] args) throws Exception {
    var env = System.getenv();
    var store = new Store(Path.of(env.get("AUTH_DB")));
    var login =
        new Login(
            store,
            env.get("OIDC_ISSUER"),
            env.get("OIDC_CLIENT_ID"),
            env.get("OIDC_CLIENT_SECRET"),
            env.get("OIDC_REDIRECT_URI"));
    if (args[0].equals("begin")) {
      var start = login.begin();
      System.out.println(start.url());
      System.out.println(start.binding());
    } else {
      var input = new Scanner(System.in);
      var user = login.finish(input.nextLine(), input.nextLine(), input.nextLine());
      System.out.println(user.issuer());
      System.out.println(user.subject());
    }
  }
}

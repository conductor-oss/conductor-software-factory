import { Link } from "react-router";
import { Empty } from "../styles/components";

// The router's error element: a page that threw while rendering. The shell stays; the content says what to do.
export function RouteError() {
  return (
    <div role="alert">
      <Empty title="Something went wrong" action={<Link className="ui-button ui-button--primary" to="/notes" reloadDocument>Reload</Link>}>
        <p className="ui-muted">This page could not be shown. Reload to try again.</p>
      </Empty>
    </div>
  );
}

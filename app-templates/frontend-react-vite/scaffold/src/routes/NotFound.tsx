import { Link } from "react-router";
import { Empty } from "../styles/components";

// The 404 page: an unknown path, or a note the API does not have.
export function NotFound() {
  return (
    <>
      <title>Page not found · Notes</title>
      <Empty title="Page not found" action={<Link className="ui-button ui-button--primary" to="/notes">Go to notes</Link>}>
        <p className="ui-muted">There is nothing at this address. It may have moved, or the link may be mistyped.</p>
      </Empty>
    </>
  );
}

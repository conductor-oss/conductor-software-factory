import Link from "next/link";
import { Empty } from "@/components/ui";

// The 404 page: any unknown path, and notFound() from a page (a note that does not exist).
export default function NotFound() {
  return (
    <Empty title="Page not found" action={<Link className="ui-button ui-button--primary" href="/notes">Go to notes</Link>}>
      <p className="ui-muted">There is nothing at this address. It may have moved, or the link may be mistyped.</p>
    </Empty>
  );
}

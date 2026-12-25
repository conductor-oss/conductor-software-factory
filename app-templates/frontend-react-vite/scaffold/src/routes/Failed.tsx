import { Button, Empty } from "../styles/components";

// The error state of a page whose request failed: a plain message and a retry.
export function Failed({ what, retry }: { what: string; retry: () => void }) {
  return (
    <div role="alert">
      <Empty title={`The ${what} could not be loaded`} action={<Button variant="primary" onClick={retry}>Try again</Button>}>
        <p className="ui-muted">Try again in a moment.</p>
      </Empty>
    </div>
  );
}

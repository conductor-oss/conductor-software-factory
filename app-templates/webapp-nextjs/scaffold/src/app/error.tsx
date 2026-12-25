"use client";
import { Button, Empty } from "@/styles/components";

// The error state of every page: what failed is logged on the server; the person sees a plain message and a retry.
export default function ErrorPage({ reset }: { error: Error & { digest?: string }; reset: () => void }) {
  return (
    <div role="alert">
      <Empty title="Something went wrong" action={<Button variant="primary" onClick={() => reset()}>Try again</Button>}>
        <p className="ui-muted">The page could not be loaded. Try again in a moment.</p>
      </Empty>
    </div>
  );
}

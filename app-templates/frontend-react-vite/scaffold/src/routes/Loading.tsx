import { Skeleton } from "../styles/components";

// The loading state of a page waiting for the API: the theme's skeletons, announced once.
export function Loading({ what }: { what: string }) {
  return (
    <div className="ui-stack" aria-busy="true">
      <span className="app-visually-hidden" role="status">Loading {what}…</span>
      <Skeleton height={44} />
      <Skeleton height={44} />
      <Skeleton height={44} />
    </div>
  );
}

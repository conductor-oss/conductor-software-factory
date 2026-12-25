/** Returns a greeting for `name`. Throws when `name` is empty. */
export function greet(name: string): string {
  if (!name) throw new Error("name is required");
  return `Hello, ${name}`;
}

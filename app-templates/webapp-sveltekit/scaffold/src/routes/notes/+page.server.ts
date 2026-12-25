import { notes } from "$lib/server";
import type { PageServerLoad } from "./$types";

// The list: read through the service on the server (never a fetch to the app's own API).
export const load: PageServerLoad = async () => ({ notes: await notes().list(50) });

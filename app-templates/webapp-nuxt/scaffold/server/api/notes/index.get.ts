import { defineEventHandler, toWebRequest } from "h3";
import { api } from "../../wiring";

// GET /api/notes?limit=50: the newest notes first.
export default defineEventHandler((event) => api.list(toWebRequest(event)));

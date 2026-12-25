import { defineEventHandler, toWebRequest } from "h3";
import { api } from "../../wiring";

// POST /api/notes: create one ({title, body}) -> 201 with the note; 400 with the field errors.
export default defineEventHandler((event) => api.create(toWebRequest(event)));

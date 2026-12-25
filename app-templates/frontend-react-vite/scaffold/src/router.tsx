import { createBrowserRouter, Navigate, type RouteObject } from "react-router";
import { NewNote } from "./routes/NewNote";
import { NoteDetail } from "./routes/NoteDetail";
import { NotesList } from "./routes/NotesList";
import { NotFound } from "./routes/NotFound";
import { RouteError } from "./routes/RouteError";
import { Shell } from "./routes/Shell";

// The routes, for the data router (React Router 7). The pages sit in a pathless route with the error element, so
// a page that throws keeps the shell around its error state.
export const routes: RouteObject[] = [
  {
    path: "/",
    element: <Shell />,
    children: [
      {
        errorElement: <RouteError />,
        children: [
          { index: true, element: <Navigate to="/notes" replace /> },
          { path: "notes", element: <NotesList /> },
          { path: "notes/new", element: <NewNote /> },
          { path: "notes/:id", element: <NoteDetail /> },
          { path: "*", element: <NotFound /> },
        ],
      },
    ],
  },
];

export const createRouter = () => createBrowserRouter(routes);

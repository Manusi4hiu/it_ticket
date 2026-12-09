import { redirect } from "react-router";
import type { Route } from "./+types/legacy-frontend";

export function loader({ request }: Route.LoaderArgs) {
  const url = new URL(request.url);
  const path = url.pathname.slice("/it_ticket/frontend".length).replace(/^\/+/, "");
  return redirect(`/${path}${url.search}`, 302);
}

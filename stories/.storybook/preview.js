// Every story answers the page's calls from fixtures (MSW); a call with no handler is an error, never a request to a daemon.
import { initialize, mswLoader } from "msw-storybook-addon";
import { loadStrings } from "../../vataga/web/strings.js";
import { fixtureOf, handlerOf } from "../mocks/handlers.js";

// Two reads are answered in every story: /health, which the router of the Frame story keeps asking after the story is left,
// and the problems of the Tasks page, of which there are none unless a story's own handler says otherwise.
initialize({ onUnhandledRequest: "error", serviceWorker: { url: "./mockServiceWorker.js" } },
  ["settings/health.json", "tasks/no_problems.json"].map((name) => handlerOf(fixtureOf(name))));

// The vendored Ionic, the page's style sheets and the theme, served from `vataga/web` as the page loads them.
const once = (make) => { const node = make(); document.head.append(node); return node; };
for (const href of ["vendor/css/ionic.bundle.css", "vendor/css/dark.class.css", "style.css"]) {
  once(() => Object.assign(document.createElement("link"), { rel: "stylesheet", href }));
}
once(() => Object.assign(document.createElement("script"), { type: "module", src: "vendor/ionic/ionic.esm.js" }));

export default {
  loaders: [mswLoader, () => loadStrings("en")],
};

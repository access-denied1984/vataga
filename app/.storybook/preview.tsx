import type { Preview } from "@storybook/react-vite";
import "@fontsource-variable/onest";
import "../src/theme/names.css";
import "../src/theme/kochet.css";
import "../src/theme/plain.css";
import "../src/parts/parts.css";
import "../src/screens/screens.css";
import { LanguageProvider } from "../src/words";

// Each story is seen in every theme and light without a change of a part: a theme only gives values to the names.
const preview: Preview = {
  globalTypes: {
    theme: { toolbar: { title: "Theme", items: ["kochet", "plain"], dynamicTitle: true } },
    language: { toolbar: { title: "Language", items: ["ru", "en"], dynamicTitle: true } },
    light: { toolbar: { title: "Light", items: ["night", "day"], dynamicTitle: true } },
  },
  initialGlobals: { theme: "kochet", light: "night", language: "ru" },
  parameters: {
    layout: "fullscreen",
    viewport: { options: {
      phone: { name: "Phone", styles: { width: "412px", height: "860px" } },
      computer: { name: "Computer", styles: { width: "1440px", height: "900px" } },
    } },
  },
  decorators: [(Story, { globals, parameters }) => {
    Object.assign(document.documentElement.dataset, { theme: globals.theme, light: globals.light });   // on the root: a menu is drawn outside of the story
    document.documentElement.lang = globals.language;
    return <LanguageProvider language={globals.language}><div className={parameters.screen ? "app" : "app loose"}><Story /></div></LanguageProvider>;
  }],
};
export default preview;

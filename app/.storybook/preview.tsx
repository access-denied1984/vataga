import type { Preview } from "@storybook/react-vite";
import "@fontsource-variable/onest";
import "../src/theme/names.css";
import "../src/theme/kochet.css";
import "../src/theme/plain.css";
import "../src/parts/parts.css";

// Each story is seen in every theme and light without a change of a part: a theme only gives values to the names.
const preview: Preview = {
  globalTypes: {
    theme: { toolbar: { title: "Theme", items: ["kochet", "plain"], dynamicTitle: true } },
    light: { toolbar: { title: "Light", items: ["night", "day"], dynamicTitle: true } },
  },
  initialGlobals: { theme: "kochet", light: "night" },
  parameters: {
    layout: "fullscreen",
    viewport: { options: {
      phone: { name: "Phone", styles: { width: "412px", height: "860px" } },
      computer: { name: "Computer", styles: { width: "1440px", height: "900px" } },
    } },
  },
  decorators: [(Story, { globals }) => {
    Object.assign(document.documentElement.dataset, { theme: globals.theme, light: globals.light });   // on the root: a menu is drawn outside of the story
    return <div className="app"><Story /></div>;
  }],
};
export default preview;

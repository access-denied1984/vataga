import { getStoryContext, type TestRunnerConfig } from "@storybook/test-runner";

const SIZES: Record<string, { width: number; height: number }> = { phone: { width: 412, height: 860 }, computer: { width: 1440, height: 900 } };

// A story that names a viewport is tested in it: the toolbar's choice alone does not reach the browser of the tests.
const config: TestRunnerConfig = {
  async preVisit(page, story) {
    const { storyGlobals } = (await getStoryContext(page, story)) as { storyGlobals?: { viewport?: { value?: string } } };
    await page.setViewportSize(SIZES[storyGlobals?.viewport?.value ?? "computer"]);
  },
};
export default config;

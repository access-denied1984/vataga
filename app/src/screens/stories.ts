import { expect, waitFor } from "storybook/test";

/** A sheet is drawn see-through for its first frame, so what is in it is waited for. */
export const visible = (element: HTMLElement) => waitFor(() => expect(element).toBeVisible());

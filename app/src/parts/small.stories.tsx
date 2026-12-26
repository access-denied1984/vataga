import type { Meta, StoryObj } from "@storybook/react-vite";
import { expect, fn, userEvent, within } from "storybook/test";
import { Button } from "./Button";
import { Field } from "./Field";
import { Status } from "./Status";
import { Switch } from "./Switch";

export default { title: "1 Small parts" } satisfies Meta;
const pressed = fn();
const stack = { display: "grid", gap: 16, maxWidth: 420 };

export const Buttons: StoryObj = {
  render: () => <div style={stack}><Button onPress={pressed}>Add to the queue</Button><Button kind="need">Merge</Button><Button kind="quiet">Return with a remark</Button><Button kind="danger">Stop the task</Button><Button isDisabled onPress={pressed}>Not yet</Button></div>,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    pressed.mockClear();
    await userEvent.click(canvas.getByRole("button", { name: "Add to the queue" }));
    await userEvent.click(canvas.getByRole("button", { name: "Not yet" }), { pointerEventsCheck: 0 });
    expect(pressed).toHaveBeenCalledTimes(1);
  },
};
export const Fields: StoryObj = {
  render: () => <div style={stack}><Field label="Project" placeholder="github.com/name/project" hint="A folder or a link" /><Field label="What to do" lines={4} defaultValue="Show the discount in the cart" /><Field label="Key" defaultValue="abc" error="The key was refused. Check that it is copied whole." /></div>,
  play: async ({ canvasElement }) => expect(within(canvasElement).getByLabelText("Key")).toHaveAccessibleDescription(/refused/),
};
export const Switches: StoryObj = {
  render: () => <div style={stack}><Switch label="Send to Telegram" hint="You can answer there" /><Switch label="Update by itself" defaultSelected /></div>,
  play: async ({ canvasElement }) => {
    const one = within(canvasElement).getByRole("switch", { name: /Send to Telegram/ });
    await userEvent.click(one);
    expect(one).toBeChecked();
  },
};
export const Statuses: StoryObj = {
  render: () => <div style={{ display: "flex", gap: 16 }}><Status status="need" label="Needs you" /><Status status="run" label="In work" /><Status status="queue" label="In the queue" /><Status status="done" label="Done" /><Status status="failed" label="Failed" /></div>,
};

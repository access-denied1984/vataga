export type TaskStatus = "need" | "run" | "queue" | "done" | "failed";

const SHAPES: Record<TaskStatus, string> = {
  need: "M12 7v6M12 16.500v.01M12 3a9 9 0 1 0 0 18a9 9 0 0 0 0-18",
  run: "M12 3a9 9 0 1 0 9 9M12 7v5l3 2",
  queue: "M12 3a9 9 0 1 0 0 18a9 9 0 0 0 0-18",
  done: "M8 12.500l3 3l5-6M12 3a9 9 0 1 0 0 18a9 9 0 0 0 0-18",
  failed: "M9 9l6 6M15 9l-6 6M12 3a9 9 0 1 0 0 18a9 9 0 0 0 0-18",
};

/** The sign of a status: a shape of its own each, so that it is not told by the colour alone. */
export const Status = ({ status, label }: { status: TaskStatus; label: string }) => (
  <svg className="status" data-status={status} viewBox="0 0 24 24" role="img" aria-label={label}><path d={SHAPES[status]} /></svg>
);

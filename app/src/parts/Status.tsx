export type TaskStatus = "need" | "run" | "queue" | "done" | "failed";

/** The sign of a status. The words of the row say it too: nothing is told by the colour alone. */
export const Status = ({ status, label }: { status: TaskStatus; label: string }) => <span className="status" data-status={status} role="img" aria-label={label} />;

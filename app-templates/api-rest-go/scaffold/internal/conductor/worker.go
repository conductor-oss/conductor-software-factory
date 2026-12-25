package conductor

import (
	"context"
	"log/slog"
	"time"
)

// pollWaitMs is how long the server holds a poll open for a task to arrive. pollGrace bounds the wait for the poll's
// response beyond that: the server always answers within its long-poll wait, so a response that never comes (a
// dropped connection the OS has not noticed) would otherwise park the poller forever while its queue fills. The bound
// covers the poll call only; executing a task and reporting its result carry no deadline.
const (
	pollWaitMs = 1000
	pollGrace  = 30 * time.Second
	// errorPause is the polling interval after a failed poll or update, before polling again.
	errorPause = time.Second
)

// Execute does a task's work and returns its output. An error fails the task, and Conductor retries it as its task
// definition says (workflows/tasks/).
type Execute func(ctx context.Context, input map[string]any) (map[string]any, error)

// Worker runs one task type.
type Worker struct {
	Client   *Client
	TaskType string
	WorkerID string
	Execute  Execute
	Log      *slog.Logger
}

// Run polls for the task type and executes each task until ctx is cancelled. A task already taken is finished and its
// result reported, even after ctx is cancelled: a shutdown stops polling, never a task in flight.
func (w *Worker) Run(ctx context.Context) {
	for ctx.Err() == nil {
		pollCtx, cancel := context.WithTimeout(ctx, time.Duration(pollWaitMs)*time.Millisecond+pollGrace)
		tasks, err := w.Client.Poll(pollCtx, w.TaskType, w.WorkerID, pollWaitMs)
		cancel()
		if err != nil {
			if ctx.Err() == nil {
				w.Log.Warn("poll failed", "taskType", w.TaskType, "err", err)
				pause(ctx, errorPause)
			}
			continue
		}
		for _, t := range tasks {
			w.runOne(context.WithoutCancel(ctx), t)
		}
	}
}

func (w *Worker) runOne(ctx context.Context, t Task) {
	r := Result{TaskID: t.TaskID, WorkflowInstanceID: t.WorkflowInstanceID, WorkerID: w.WorkerID, Status: "COMPLETED"}
	out, err := w.Execute(ctx, t.InputData)
	if err != nil {
		r.Status, r.ReasonForIncompletion = "FAILED", err.Error()
		w.Log.Warn("task failed", "taskType", w.TaskType, "taskId", t.TaskID, "err", err)
	}
	r.OutputData = out
	for {
		if err := w.Client.Update(ctx, r); err != nil {
			w.Log.Warn("task result not reported; reporting again", "taskId", t.TaskID, "err", err)
			pause(ctx, errorPause)
			continue
		}
		return
	}
}

func pause(ctx context.Context, d time.Duration) {
	t := time.NewTimer(d)
	defer t.Stop()
	select {
	case <-ctx.Done():
	case <-t.C:
	}
}

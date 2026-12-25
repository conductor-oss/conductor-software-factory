// Package conductor talks to a Conductor server over its REST API (CONDUCTOR_SERVER_URL): it starts workflows and
// runs this service's workers. Every workflow and task it names is defined in workflows/.
//
// It is a small client of three endpoints instead of the conductor-go SDK: the SDK puts a 30 s deadline on every
// HTTP call it makes (and a 30 s dial deadline), which would cut off a slow task update, and it brings logrus, zap and
// a Prometheus client into the module. This service adds no request deadlines.
package conductor

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"strings"
)

// Client is a Conductor REST client.
type Client struct {
	BaseURL string // e.g. http://localhost:8080/api
	HTTP    *http.Client
}

// New returns a client for the server at baseURL.
func New(baseURL string) *Client {
	return &Client{BaseURL: strings.TrimRight(baseURL, "/"), HTTP: &http.Client{}}
}

// Start starts the workflow by name (the server runs its registered version) and returns its id.
func (c *Client) Start(ctx context.Context, name string, input map[string]any) (string, error) {
	body, err := c.do(ctx, http.MethodPost, "/workflow/"+url.PathEscape(name), input)
	if err != nil {
		return "", err
	}
	return strings.TrimSpace(string(body)), nil
}

// Task is the part of a polled task a worker reads.
type Task struct {
	TaskID             string         `json:"taskId"`
	WorkflowInstanceID string         `json:"workflowInstanceId"`
	TaskType           string         `json:"taskDefName"`
	InputData          map[string]any `json:"inputData"`
}

// Result is what a worker reports for a task.
type Result struct {
	TaskID                string         `json:"taskId"`
	WorkflowInstanceID    string         `json:"workflowInstanceId"`
	WorkerID              string         `json:"workerId"`
	Status                string         `json:"status"` // COMPLETED, FAILED or FAILED_WITH_TERMINAL_ERROR
	OutputData            map[string]any `json:"outputData,omitempty"`
	ReasonForIncompletion string         `json:"reasonForIncompletion,omitempty"`
}

// Poll asks for up to one task of the type, waiting on the server up to waitMs for one to arrive (a long poll).
func (c *Client) Poll(ctx context.Context, taskType, workerID string, waitMs int) ([]Task, error) {
	q := url.Values{"workerid": {workerID}, "count": {"1"}, "timeout": {fmt.Sprint(waitMs)}}
	body, err := c.do(ctx, http.MethodGet, "/tasks/poll/batch/"+url.PathEscape(taskType)+"?"+q.Encode(), nil)
	if err != nil || len(bytes.TrimSpace(body)) == 0 {
		return nil, err
	}
	var tasks []Task
	return tasks, json.Unmarshal(body, &tasks)
}

// Update reports a task's result.
func (c *Client) Update(ctx context.Context, r Result) error {
	_, err := c.do(ctx, http.MethodPost, "/tasks", r)
	return err
}

func (c *Client) do(ctx context.Context, method, path string, in any) ([]byte, error) {
	var body io.Reader
	if in != nil {
		b, err := json.Marshal(in)
		if err != nil {
			return nil, err
		}
		body = bytes.NewReader(b)
	}
	req, err := http.NewRequestWithContext(ctx, method, c.BaseURL+path, body)
	if err != nil {
		return nil, err
	}
	if in != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	res, err := c.HTTP.Do(req)
	if err != nil {
		return nil, err
	}
	defer func() { _ = res.Body.Close() }()
	out, err := io.ReadAll(res.Body)
	if err != nil {
		return nil, err
	}
	if res.StatusCode >= 300 {
		return nil, fmt.Errorf("conductor %s %s: %s: %s", method, path, res.Status, strings.TrimSpace(string(out)))
	}
	return out, nil
}

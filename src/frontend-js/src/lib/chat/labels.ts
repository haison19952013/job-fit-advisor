/** Words for what the agent is doing, shown while a tool runs (the same list as the Streamlit page). */
export const STEP_LABELS: Record<string, string> = {
  list_my_files: "Checking your files",
  score_jobs: "Scoring your CV against the jobs (about 15 seconds per job)",
  get_report: "Reading the report",
  memory_read: "Looking at your earlier scores",
  remember: "Saving a note about you",
  recall: "Looking at your notes",
  researcher: "Researching the company (about 20 seconds)",
  google_search_agent: "Searching the web (Google)",
  web_search: "Searching the web (Tavily)",
  fetch_url: "Reading a web page",
  get_company_profile: "Checking the company database",
  prepare_application: "Checking the job can be applied to",
  job_application: "Preparing your application",
  get_application_context: "Reading the job details",
  draft_application_email: "Writing the draft email",
  send_application_email: "Asking for your approval",
  adk_request_confirmation: "Waiting for your approval",
};

/** A tool without a label is shown by its name, with spaces. Own property only: a tool named "constructor" must not match. */
export const stepLabel = (tool: string): string =>
  Object.hasOwn(STEP_LABELS, tool) ? (STEP_LABELS[tool] as string) : tool.replaceAll("_", " ");

export type AttachChoice = "auto" | "cv" | "jd";
export type FileKind = "cv" | "jd";

const CV_HINT = /cv|resume|curriculum/i;

/** Auto: a file with cv, resume or curriculum in its name is the CV, any other is a job description. */
export function kindOf(name: string, choice: AttachChoice): FileKind {
  if (choice !== "auto") return choice;
  return CV_HINT.test(name) ? "cv" : "jd";
}

export const KIND_TEXT: Record<FileKind, string> = { cv: "CV", jd: "job description" };

export const GREETING =
  "Hi! Attach your CV and one or more job descriptions (PDF or text) and tell me what you need, for example *score these jobs for me*.";

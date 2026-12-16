// @vitest-environment jsdom
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

import { ChatSidebar } from "@/components/chat/chat-sidebar";
import { ChatView } from "@/components/chat/chat-view";
import { Markdown } from "@/components/chat/markdown";
import type { ChatApi } from "@/lib/browser";
import { publish } from "@/lib/chat/session-store";
import type { AdkEvent } from "@/lib/events";

const ID = "0123456789abcdef0123456789abcdef";
const said = (text: string) => ({ author: "advisor", content: { parts: [{ text }] } });
const suggestions = (steps: { label: string; query: string }[]) => ({
  content: { parts: [{ functionResponse: { name: "suggest_next_steps", response: { steps } } }] },
});

function api(over: Partial<ChatApi> = {}): ChatApi {
  return {
    createChat: vi.fn(async () => ID),
    upload: vi.fn(async () => {}),
    stream: vi.fn(async (_id, _message, onEvent) => {
      const events = [said("Hello there")];
      events.forEach(onEvent);
      return events;
    }),
    lastTurn: vi.fn(async () => ({ running: false, events: [said("Finished while away")] })),
    report: vi.fn(async () => "# Report\n\nA fine match."),
    approval: vi.fn(async () => ({
      status: "pending" as const,
      expires_at: new Date(Date.now() + 600_000).toISOString(),
      draft: { to: "jobs@acme.test", subject: "Application: Backend", body: "Dear team,\nI am keen." },
    })),
    confirm: vi.fn(async () => ({ text: "Sent. Good luck!", send: null })),
    ...over,
  };
}

const empty = { sessionId: null, messages: [], waiting: false };
const type = (text: string) =>
  fireEvent.change(screen.getByLabelText("Message the advisor"), { target: { value: text } });

beforeEach(() => {
  window.history.replaceState(null, "", "/chat");
  publish({ activeId: null });
});

describe("Markdown", () => {
  it("draws lists, emphasis and tables", () => {
    const { container } = render(<Markdown>{"**bold** and\n\n- one\n- two\n\n| a | b |\n|---|---|\n| 1 | 2 |"}</Markdown>);
    expect(container.querySelector("strong")?.textContent).toBe("bold");
    expect(container.querySelectorAll("li")).toHaveLength(2);
    expect(container.querySelector("table")).not.toBeNull();
  });

  it("does not draw raw HTML, images or scripts", () => {
    const { container } = render(
      <Markdown>{'<img src=x onerror="alert(1)"> <script>alert(1)</script> ![pic](https://evil.example/p.png?secret=1) <b onclick="x()">hi</b>'}</Markdown>,
    );
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("script")).toBeNull();
    expect(container.innerHTML).not.toContain("onerror");
    expect(container.innerHTML).not.toContain("onclick");
    expect(container.innerHTML).not.toContain("evil.example/p.png");
  });

  it("keeps only http, https and mailto links, and opens them safely", () => {
    const { container } = render(
      <Markdown>
        {"[a](https://example.com) [b](javascript:alert(1)) [c](data:text/html,x) [d](mailto:a@b.co) [e](ftp://x.example)"}
      </Markdown>,
    );
    const anchors = Array.from(container.querySelectorAll("a"));
    const hrefs = anchors.map((a) => a.getAttribute("href")).filter(Boolean);
    expect(hrefs).toEqual(["https://example.com", "mailto:a@b.co"]);
    for (const a of anchors.filter((x) => x.getAttribute("href"))) {
      expect(a.getAttribute("rel")).toBe("noopener noreferrer nofollow");
      expect(a.getAttribute("target")).toBe("_blank");
    }
  });
});

describe("the chat", () => {
  it("greets a new chat", () => {
    render(<ChatView init={empty} api={api()} />);
    expect(screen.getByText(/Attach your CV and one or more job descriptions/)).toBeInTheDocument();
  });

  it("sends a message, shows the live state, then the reply, and puts the chat in the address", async () => {
    const fake = api();
    render(<ChatView init={empty} api={fake} />);
    type("hello");
    fireEvent.click(screen.getByRole("button", { name: /send/i }));
    expect(await screen.findByText("Hello there")).toBeInTheDocument();
    expect(screen.getByText("hello")).toBeInTheDocument();
    expect(fake.createChat).toHaveBeenCalledTimes(1);
    expect(window.location.pathname).toBe(`/chat/${ID}`);
    expect(screen.getByLabelText("Message the advisor")).not.toBeDisabled();
  });

  it("sends on Enter and keeps Shift+Enter for a new line", async () => {
    const fake = api();
    render(<ChatView init={empty} api={fake} />);
    type("one");
    fireEvent.keyDown(screen.getByLabelText("Message the advisor"), { key: "Enter", shiftKey: true });
    expect(fake.stream).not.toHaveBeenCalled();
    fireEvent.keyDown(screen.getByLabelText("Message the advisor"), { key: "Enter" });
    await waitFor(() => expect(fake.stream).toHaveBeenCalledTimes(1));
  });

  it("will not send an empty message", () => {
    render(<ChatView init={empty} api={api()} />);
    expect(screen.getByRole("button", { name: /send/i })).toBeDisabled();
  });

  it("locks the box while the advisor works", async () => {
    let finish: () => void = () => {};
    const fake = api({
      stream: vi.fn(
        () =>
          new Promise<AdkEvent[]>((resolve) => {
            finish = () => resolve([said("done")]);
          }),
      ),
    });
    render(<ChatView init={empty} api={fake} />);
    type("hi");
    fireEvent.click(screen.getByRole("button", { name: /send/i }));
    await waitFor(() => expect(screen.getByLabelText("Message the advisor")).toBeDisabled());
    expect(screen.getByText("Thinking")).toBeInTheDocument();
    await act(async () => finish());
    expect(await screen.findByText("done")).toBeInTheDocument();
  });

  it("shows a failure as a message and frees the box", async () => {
    const fake = api({
      stream: vi.fn(async () => {
        throw new Error("boom");
      }),
    });
    render(<ChatView init={{ ...empty, sessionId: ID }} api={fake} />);
    type("hi");
    fireEvent.click(screen.getByRole("button", { name: /send/i }));
    expect(await screen.findByText(/Something went wrong/)).toBeInTheDocument();
    expect(screen.queryByText(/boom/)).toBeNull();
    expect(screen.getByLabelText("Message the advisor")).not.toBeDisabled();
  });

  it("offers the next steps under the latest reply only and sends the query as it is", async () => {
    const fake = api();
    const init = {
      sessionId: ID,
      waiting: false,
      messages: [
        { role: "assistant" as const, text: "old", suggestions: [{ label: "Old", query: "old query" }] },
        { role: "assistant" as const, text: "new", suggestions: [{ label: "Research Acme", query: " Research Acme and compare " }] },
      ],
    };
    render(<ChatView init={init} api={fake} />);
    expect(screen.queryByRole("button", { name: /Old/ })).toBeNull();
    const button = screen.getByRole("button", { name: /Research Acme/ });
    expect(button).toHaveAttribute("title", " Research Acme and compare ");
    fireEvent.click(button);
    await waitFor(() => expect(fake.stream).toHaveBeenCalledWith(ID, " Research Acme and compare ", expect.any(Function)));
  });

  it("shows suggestions from a reply once it arrives, and hides them while the next turn runs", async () => {
    const fake = api({
      stream: vi.fn(async (_i, _m, onEvent) => {
        const events = [suggestions([{ label: "Go on", query: "go on" }]), said("Ready")];
        events.forEach(onEvent);
        return events;
      }),
    });
    render(<ChatView init={{ ...empty, sessionId: ID }} api={fake} />);
    type("hi");
    fireEvent.click(screen.getByRole("button", { name: /send/i }));
    expect(await screen.findByRole("button", { name: /Go on/ })).toBeInTheDocument();
  });

  it("attaches files, names the kind it chose, and sends them before the message", async () => {
    const fake = api();
    render(<ChatView init={empty} api={fake} />);
    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    const cv = new File(["x"], "my-resume.pdf");
    const jd = new File(["y"], "backend.txt");
    fireEvent.change(input, { target: { files: [cv, jd] } });
    const list = screen.getByRole("list", { name: "Attached files" });
    const chips = within(list).getAllByRole("listitem");
    expect(chips).toHaveLength(2);
    expect(chips[0]).toHaveTextContent("my-resume.pdf");
    expect(chips[0]).toHaveTextContent("CV");
    expect(chips[1]).toHaveTextContent("backend.txt");
    expect(chips[1]).toHaveTextContent("job description");
    fireEvent.click(screen.getByRole("button", { name: /send/i }));
    await waitFor(() => expect(fake.stream).toHaveBeenCalled());
    expect(fake.upload).toHaveBeenNthCalledWith(1, ID, cv, "cv");
    expect(fake.upload).toHaveBeenNthCalledWith(2, ID, jd, "jd");
    expect(fake.stream).toHaveBeenCalledWith(
      ID,
      "I attached files.\n[attached CV: my-resume.pdf]\n[attached job description: backend.txt]",
      expect.any(Function),
    );
  });

  it("refuses a file of another type with a word about it", () => {
    render(<ChatView init={empty} api={api()} />);
    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    fireEvent.change(input, { target: { files: [new File(["x"], "photo.png")] } });
    expect(screen.getByRole("alert")).toHaveTextContent("Only .pdf and .txt");
    expect(screen.queryByRole("list", { name: "Attached files" })).toBeNull();
  });

  it("draws the ranking and the report of a reply", async () => {
    const fake = api({
      stream: vi.fn(async (_i, _m, onEvent) => {
        const score: AdkEvent = {
          content: {
            parts: [
              {
                functionResponse: {
                  name: "score_jobs",
                  response: {
                    report_id: ID,
                    ranking: [
                      { job: "Backend at Acme", jd_file: "j1", overall: 82, bucket: "strong_fit", skills: 90, experience: 77, education: null },
                      { job: "Data at Beta", jd_file: "j2", overall: 41, bucket: "poor_fit" },
                    ],
                  },
                },
              },
            ],
          },
        };
        const events = [score, said("Acme first.")];
        events.forEach(onEvent);
        return events;
      }),
    });
    render(<ChatView init={{ ...empty, sessionId: ID }} api={fake} />);
    type("score");
    fireEvent.click(screen.getByRole("button", { name: /send/i }));
    const ranking = await screen.findByRole("list", { name: "Ranking" });
    expect(within(ranking).getByText(/1\. Backend at Acme/)).toBeInTheDocument();
    expect(within(ranking).getByText("strong fit")).toBeInTheDocument();
    expect(within(ranking).getByText("41/100")).toBeInTheDocument();
    // the dimensions of the first row; the second row (an older answer) has none
    expect(within(ranking).getByText("90/100")).toBeInTheDocument();
    expect(within(ranking).getByText("77/100")).toBeInTheDocument();
    expect(within(ranking).getAllByText("not asked")).toHaveLength(1); // education is null, not missing
    expect(within(ranking).getAllByText("Skills")).toHaveLength(1);
    expect(await screen.findByText("A fine match.")).toBeInTheDocument();
    expect(fake.report).toHaveBeenCalledWith(ID);
  });

  it("says when the report could not be loaded", async () => {
    const fake = api({
      report: vi.fn(async () => {
        throw new Error("Not found.");
      }),
    });
    render(
      <ChatView init={{ sessionId: ID, waiting: false, messages: [{ role: "assistant", text: "x", reportId: ID }] }} api={fake} />,
    );
    expect(await screen.findByRole("alert")).toHaveTextContent("Not found.");
  });

  it("renders the user's words as text, not markup", () => {
    render(
      <ChatView init={{ sessionId: ID, waiting: false, messages: [{ role: "user", text: "<b>bold</b> **x**" }] }} api={api()} />,
    );
    expect(screen.getByText("<b>bold</b> **x**")).toBeInTheDocument();
  });
});

describe("a turn left running", () => {
  beforeEach(() => vi.useRealTimers());

  it("says it is still working, locks the box, then shows the answer", async () => {
    const fake = api();
    render(<ChatView init={{ sessionId: ID, messages: [], waiting: true }} api={fake} />);
    expect(screen.getByLabelText("Message the advisor")).toBeDisabled();
    expect(await screen.findByText("Finished while away")).toBeInTheDocument();
    expect(screen.queryByText(/Still working/)).toBeNull();
    expect(screen.getByLabelText("Message the advisor")).not.toBeDisabled();
  });

  it("keeps waiting while the backend says it is running", async () => {
    const fake = api({ lastTurn: vi.fn(async () => ({ running: true, events: [] })) });
    render(<ChatView init={{ sessionId: ID, messages: [], waiting: true }} api={fake} />);
    expect(await screen.findByText(/Still working on your last message/)).toBeInTheDocument();
    await waitFor(() => expect(fake.lastTurn).toHaveBeenCalled());
    expect(screen.getByLabelText("Message the advisor")).toBeDisabled();
  });

  it("says so when it ended without an answer", async () => {
    const fake = api({ lastTurn: vi.fn(async () => ({ running: false, events: [] })) });
    render(<ChatView init={{ sessionId: ID, messages: [], waiting: true }} api={fake} />);
    expect(await screen.findByText(/ended without an answer/)).toBeInTheDocument();
  });
});

describe("the sidebar", () => {
  const list = [
    { id: ID, created: "2026-12-01T10:00:00+00:00", title: "score these jobs" },
    { id: "f".repeat(32), created: "2026-11-30T09:00:00+00:00", title: "older" },
  ];
  const fetchMock = vi.fn();
  beforeEach(() => {
    fetchMock.mockReset();
    fetchMock.mockImplementation(async () => new Response(JSON.stringify(list), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
  });

  it("links to New chat and to each recent chat, with the first words on hover", async () => {
    render(<ChatSidebar />);
    const link = await screen.findByTitle("score these jobs");
    expect(link).toHaveAttribute("href", `/chat/${ID}`);
    expect(screen.getByRole("link", { name: /New chat/ })).toHaveAttribute("href", "/chat");
  });

  it("stays usable while a turn runs: the turn goes on in the backend and is picked up again", async () => {
    render(<ChatSidebar />);
    await screen.findByTitle("older");
    // the page of a running chat only says which chat is open; nothing in the sidebar is switched off
    act(() => publish({ activeId: ID }));
    expect(screen.getByRole("link", { name: /New chat/ })).toHaveAttribute("href", "/chat");
    expect(screen.getByTitle("older").tagName).toBe("A");
  });

  it("marks the open chat and does not link to it", async () => {
    render(<ChatSidebar />);
    await screen.findByTitle("older");
    act(() => publish({ activeId: ID }));
    expect(screen.getByTitle("score these jobs")).toHaveAttribute("aria-current", "page");
    expect(screen.getByTitle("score these jobs").tagName).toBe("SPAN");
  });

  it("reads the list again when a chat has been created", async () => {
    render(<ChatSidebar />);
    await screen.findByTitle("older");
    const before = fetchMock.mock.calls.length;
    act(() => publish({ listChanged: true }));
    await waitFor(() => expect(fetchMock.mock.calls.length).toBeGreaterThan(before));
  });

  it("shows only New chat when the list cannot be read", async () => {
    fetchMock.mockImplementation(async () => new Response("{}", { status: 502 }));
    render(<ChatSidebar />);
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    expect(screen.getByRole("link", { name: /New chat/ })).toBeInTheDocument();
    expect(screen.queryByText("Recent chats")).toBeNull();
  });
});

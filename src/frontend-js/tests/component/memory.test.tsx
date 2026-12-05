// @vitest-environment jsdom
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const refresh = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh, replace: vi.fn() }) }));

import { NoteList } from "@/components/memory/note-list";
import { deleteNote } from "@/lib/browser";
import type { Note } from "@/lib/schemas";

const notes: Note[] = [
  { id: "123e4567-e89b-12d3-a456-426614174001", kind: "preference", note: "Prefers remote roles in Europe.", created_at: 1700000001 },
  { id: "123e4567-e89b-12d3-a456-426614174002", kind: "background", note: "Writes Rust and Go.", created_at: 1700000000 },
];

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

const fetchMock = vi.fn();

beforeEach(() => {
  refresh.mockReset();
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
});

describe("NoteList", () => {
  it("shows each note as plain text with its kind", () => {
    render(<NoteList notes={notes} />);
    expect(screen.getByText("Prefers remote roles in Europe.")).toBeInTheDocument();
    expect(screen.getByText("preference")).toBeInTheDocument();
    expect(screen.getAllByText(/^saved/).length).toBeGreaterThan(0);
  });

  it("shows a note's markup as text: no image, no link, no script", () => {
    const hostile = '<img src=x onerror="alert(1)"> [a](https://evil.test) <script>x()</script>';
    const { container } = render(<NoteList notes={[{ ...notes[0]!, note: hostile }]} />);
    expect(container.querySelector("img, a, script")).toBeNull();
    expect(screen.getByText(hostile)).toBeInTheDocument();
  });

  it("asks before deleting, and Cancel changes nothing", () => {
    render(<NoteList notes={notes} />);
    fireEvent.click(screen.getAllByRole("button", { name: /Delete note: Prefers remote/ })[0]!);
    expect(screen.getByText("Delete this note?")).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByText("Delete this note?")).not.toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("asks about one note at a time", () => {
    render(<NoteList notes={notes} />);
    fireEvent.click(screen.getByRole("button", { name: /Delete note: Prefers remote/ }));
    fireEvent.click(screen.getByRole("button", { name: /Delete note: Writes Rust/ }));
    expect(screen.getAllByText("Delete this note?")).toHaveLength(1);
  });

  it("deletes through this app's own route with the header the server requires, then refreshes", async () => {
    fetchMock.mockResolvedValue(json({ deleted: notes[0]!.id }));
    render(<NoteList notes={notes} />);
    fireEvent.click(screen.getByRole("button", { name: /Delete note: Prefers remote/ }));
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(screen.queryByText("Prefers remote roles in Europe.")).not.toBeInTheDocument());
    expect(fetchMock).toHaveBeenCalledWith(`/api/memory/${notes[0]!.id}`, {
      method: "DELETE",
      headers: { "X-Requested-With": "job-fit-web" },
    });
    expect(screen.getByText("Writes Rust and Go.")).toBeInTheDocument();
    expect(refresh).toHaveBeenCalled();
  });

  it("keeps the note and says why when the delete fails", async () => {
    fetchMock.mockResolvedValue(json({ error: "That service is not running." }, 503));
    render(<NoteList notes={notes} />);
    fireEvent.click(screen.getByRole("button", { name: /Delete note: Prefers remote/ }));
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("That service is not running.");
    expect(screen.getByText("Prefers remote roles in Europe.")).toBeInTheDocument();
    expect(refresh).not.toHaveBeenCalled();
  });

  it("cannot be double-clicked into two deletes", async () => {
    let finish!: (response: Response) => void;
    fetchMock.mockReturnValue(new Promise<Response>((resolve) => (finish = resolve)));
    render(<NoteList notes={notes} />);
    fireEvent.click(screen.getByRole("button", { name: /Delete note: Prefers remote/ }));
    const confirm = screen.getByRole("button", { name: "Delete" });
    fireEvent.click(confirm);
    fireEvent.click(confirm);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("button", { name: "Deleting…" })).toBeDisabled();
    finish(json({ deleted: notes[0]!.id }));
    await waitFor(() => expect(refresh).toHaveBeenCalled());
  });

  it("renders nothing for an empty list (the page shows its own empty state)", () => {
    const { container } = render(<NoteList notes={[]} />);
    expect(container).toBeEmptyDOMElement();
  });
});

describe("deleteNote (the browser side)", () => {
  it("is ok on a 200", async () => {
    fetchMock.mockResolvedValue(json({ deleted: "x" }));
    expect(await deleteNote("x")).toEqual({ ok: true });
  });

  it("gives the server's sentence on an error, or a fixed one when it is not JSON", async () => {
    fetchMock.mockResolvedValueOnce(json({ error: "Not found." }, 404));
    expect(await deleteNote("x")).toEqual({ ok: false, message: "Not found." });
    fetchMock.mockResolvedValueOnce(new Response("<html>", { status: 500 }));
    expect(await deleteNote("x")).toEqual({ ok: false, message: "Something went wrong. Please try again." });
  });

  it("says so when the server cannot be reached", async () => {
    fetchMock.mockRejectedValue(new TypeError("Failed to fetch"));
    expect(await deleteNote("x")).toEqual({ ok: false, message: "The server could not be reached." });
  });

  it("encodes the id, so it cannot change the path", async () => {
    fetchMock.mockResolvedValue(json({}));
    await deleteNote("../x?y#z");
    expect(fetchMock.mock.calls[0]![0]).toBe("/api/memory/..%2Fx%3Fy%23z");
  });
});

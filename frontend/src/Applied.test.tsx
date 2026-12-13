import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it } from "vitest";
import { axe } from "vitest-axe";
import App from "./App";
import type { AppliedEntry, Job } from "./api/types";
import { server } from "./test/msw/server";

const AXE = { rules: { "color-contrast": { enabled: false } } };

const entry = (over: Partial<AppliedEntry> = {}): AppliedEntry => ({
  posting_id: 1,
  company: "Larkspur Energy",
  title: "Cloud Engineer",
  applied_on: "2026-12-10",
  note: "內部推薦",
  resume_version_id: 7,
  score: {
    screening_score: 77,
    hard_filter_passed: true,
    assessment: {
      overall_score: 84,
      recommendation: "apply",
      model: "claude-sonnet-5-5",
      assessed_at: "2026-12-09T08:00:00+00:00",
    },
    assessment_withheld: false,
  },
  ...over,
});

const candidate = (id: number): Job => ({
  id,
  source: "linkedin",
  url: null,
  company: `Company ${id}`,
  title: `Role ${id}`,
  location: null,
  salary_text: null,
  first_seen_at: "2026-12-13T00:00:00Z",
  seen_count: 1,
  triage_status: "shortlisted",
  jd_status: "snippet_only",
  jd_parse_status: "pending",
  screening: {
    score: 80,
    reason: "r",
    hard_filter_passed: true,
    hard_filter_reasons: [],
    matched_items: [],
  },
});

beforeEach(() => {
  window.location.hash = "";
});

describe("the application history", () => {
  it("shows the AI score the job had on the day it was applied, and the date", async () => {
    server.use(
      http.get("/api/applications", () => HttpResponse.json([entry()])),
    );
    window.location.hash = "#/applied";
    render(<App />);

    const row = await screen.findByRole("listitem", {
      name: /Larkspur Energy/,
    });
    expect(
      within(row).getByLabelText("投遞當時的適配度評估 84 分"),
    ).toBeInTheDocument();
    expect(within(row).getByText(/2026\/12\/10 投遞/)).toBeInTheDocument();
    expect(within(row).getByText("77")).toBeInTheDocument(); // the first-pass score
    expect(within(row).getByText(/建議投遞/)).toBeInTheDocument();
    expect(within(row).getByText(/claude-sonnet-5-5/)).toBeInTheDocument();
    expect(within(row).getByText("內部推薦")).toBeInTheDocument();
    expect(within(row).getByText("快照 #7")).toBeInTheDocument();
    expect(document.title).toBe("投遞紀錄 · 求職助理");
    expect(await axe(document.body, AXE)).toHaveNoViolations();
  });

  it("says so when there was no assessment, or demo mode hid it", async () => {
    server.use(
      http.get("/api/applications", () =>
        HttpResponse.json([
          entry({
            posting_id: 1,
            company: "NoAssess",
            score: {
              screening_score: null,
              hard_filter_passed: null,
              assessment: null,
              assessment_withheld: false,
            },
          }),
          entry({
            posting_id: 2,
            company: "Hidden",
            score: {
              screening_score: 60,
              hard_filter_passed: true,
              assessment: null,
              assessment_withheld: true,
            },
          }),
        ]),
      ),
    );
    window.location.hash = "#/applied";
    render(<App />);
    expect(await screen.findByText("投遞前沒有做評估")).toBeInTheDocument();
    expect(
      screen.getByText("示範模式不顯示以私人資料產生的評分"),
    ).toBeInTheDocument();
  });

  it("has an empty state that points to the candidates", async () => {
    server.use(http.get("/api/applications", () => HttpResponse.json([])));
    window.location.hash = "#/applied";
    render(<App />);
    expect(
      await screen.findByRole("heading", { name: "還沒有投遞紀錄" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "看候選清單" })).toHaveAttribute(
      "href",
      "#/candidates",
    );
  });

  it("reports a failed load", async () => {
    server.use(
      http.get("/api/applications", () =>
        HttpResponse.json(
          { error: { code: "x", message: "x" } },
          { status: 500 },
        ),
      ),
    );
    window.location.hash = "#/applied";
    render(<App />);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "無法讀取投遞紀錄",
    );
  });

  it("is in the navigation", async () => {
    server.use(http.get("/api/applications", () => HttpResponse.json([])));
    window.location.hash = "#/applied";
    render(<App />);
    const link = await screen.findByRole("link", { name: "投遞紀錄" });
    expect(link).toHaveAttribute("aria-current", "page");
  });
});

describe("marking a candidate as applied", () => {
  function serveCandidates() {
    const puts: unknown[] = [];
    let applied: AppliedEntry[] = [];
    server.use(
      http.get("/api/jobs", () =>
        HttpResponse.json({ jobs: [candidate(1)], count: 1, filtered_out: 0 }),
      ),
      http.get("/api/applications", () => HttpResponse.json(applied)),
      http.put("/api/jobs/:id/application", async ({ request, params }) => {
        const body = (await request.json()) as {
          status: string;
          applied_on: string | null;
          note: string | null;
        };
        puts.push(body);
        applied =
          body.status === "applied"
            ? [
                entry({
                  posting_id: Number(params.id),
                  company: "Company 1",
                  applied_on: body.applied_on,
                  note: body.note,
                }),
              ]
            : [];
        return HttpResponse.json({
          posting_id: 1,
          status: body.status,
          applied_on: body.applied_on,
          note: body.note,
          resume_version_id: null,
          score: null,
        });
      }),
    );
    return puts;
  }

  it("saves the date and note, then shows the applied mark and lets it go back", async () => {
    const puts = serveCandidates();
    const user = userEvent.setup();
    window.location.hash = "#/candidates";
    render(<App />);

    await user.click(await screen.findByRole("button", { name: "標記已投遞" }));
    await user.type(screen.getByLabelText("備註"), "官網投遞");
    await user.click(screen.getByRole("button", { name: "儲存紀錄" }));

    expect(
      await screen.findByText(/已投遞 \d{4}\/\d{2}\/\d{2}/),
    ).toBeInTheDocument();
    expect(puts[0]).toMatchObject({ status: "applied", note: "官網投遞" });

    await user.click(screen.getByRole("button", { name: "改回未投遞" }));
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: "標記已投遞" }),
      ).toBeInTheDocument(),
    );
    expect(puts[1]).toMatchObject({ status: "preparing" });
  });

  it("says so when saving fails and keeps the form", async () => {
    serveCandidates();
    server.use(
      http.put("/api/jobs/:id/application", () =>
        HttpResponse.json(
          { error: { code: "x", message: "x" } },
          { status: 500 },
        ),
      ),
    );
    const user = userEvent.setup();
    window.location.hash = "#/candidates";
    render(<App />);
    await user.click(await screen.findByRole("button", { name: "標記已投遞" }));
    await user.click(screen.getByRole("button", { name: "儲存紀錄" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("儲存失敗");
    expect(
      screen.getByRole("button", { name: "儲存紀錄" }),
    ).toBeInTheDocument();
  });
});

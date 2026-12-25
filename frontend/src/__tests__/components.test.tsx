import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { createRef } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ConversationTurnCard } from "../features/conversation/ConversationTurnCard";
import { IndexStatus } from "../shared/components/IndexStatus";
import { SettingsDialog } from "../features/settings/SettingsDialog";
import type { AnswerTurn, BookStatus, PublicSettings } from "../shared/types/reader";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const baseBook: BookStatus = {
  id: "a".repeat(32),
  title: "北渡口",
  author: "作者",
  chapter_count: 2,
  has_cover: 0,
  progress_chapter: 0,
  progress_offset: 10,
  progress_revision: 1,
  index_version: 2,
  total: 12,
  indexed: 4,
  index_state: "building",
  index_error: null,
};

describe("IndexStatus", () => {
  it("renders failed retry action and outdated message without progress bar", () => {
    const onRetry = vi.fn();
    const { rerender, container } = render(
      <IndexStatus
        book={{ ...baseBook, index_state: "failed", index_error: "模型不可用" }}
        onRetry={onRetry}
      />,
    );
    expect(screen.getByText("模型不可用")).toBeTruthy();
    expect(container.querySelector("progress")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "重试" }));
    expect(onRetry).toHaveBeenCalledWith(baseBook.id);

    rerender(<IndexStatus book={{ ...baseBook, index_state: "outdated" }} onRetry={onRetry} />);
    expect(screen.getByText("请在书架重新上传同一份 EPUB。阅读进度会保留。")).toBeTruthy();
    expect(container.querySelector("progress")).toBeNull();
  });
});

describe("ConversationTurnCard", () => {
  it("renders inline citations, collapsed evidence details, and trace jump callbacks", () => {
    const onJumpTo = vi.fn();
    const turn: AnswerTurn = {
      id: "t1",
      question: "灯塔是什么？",
      answer: "灯塔是求救暗号 [1,2]。",
      boundary: { chapter: 1, offset: 5 },
      missing_evidence: false,
      evidence: [
        {
          number: 1,
          block: 1,
          chapter: 0,
          start: 0,
          end: 8,
          text: "约定好的求救暗号",
          sources: ["recent", "retrieved"],
        },
        {
          number: 2,
          block: 3,
          chapter: 1,
          start: 0,
          end: 6,
          text: "改道北渡口",
          sources: ["retrieved"],
        },
      ],
      retrieval: {
        calls: [
          {
            tool: "search_hybrid",
            arguments: { query: "灯塔" },
            evidence: [1, 2],
            details: {
              vector: [{ block: 1, chapter: 0, start: 0, end: 8, rank: 1, score: 0.8765 }],
            },
          },
        ],
        model_requests: 1,
        call_count: 1,
        budgets: {},
      },
    };

    const { container } = render(<ConversationTurnCard turn={turn} reveal onJumpTo={onJumpTo} />);
    const evidenceList = container.querySelector(".evidence-list") as HTMLDetailsElement;
    expect(evidenceList.open).toBe(false);

    fireEvent.click(screen.getByRole("button", { name: "[2]" }));
    expect(onJumpTo).toHaveBeenCalledWith(turn.evidence[1]);
    expect(screen.getByText("检索详情 · 工具调用 1 次")).toBeTruthy();
  });
});

describe("SettingsDialog", () => {
  it("clears unsaved API key and hides OpenAI-only fields when switching providers", async () => {
    const settings: PublicSettings = {
      provider: "openai",
      base_url: "https://api.example.com/v1",
      model: "legacy-model",
      has_api_key: true,
      profiles: {
        openai: {
          provider: "openai",
          base_url: "https://api.example.com/v1",
          model: "legacy-model",
          has_api_key: true,
        },
        codex: {
          provider: "codex",
          base_url: "",
          model: "codex-default",
          has_api_key: false,
        },
        antigravity: {
          provider: "antigravity",
          base_url: "",
          model: "",
          has_api_key: false,
        },
      },
    };

    const savedSettings: PublicSettings = {
      ...settings,
      provider: "codex",
      base_url: "",
      model: "codex-next",
      has_api_key: false,
    };

    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url === "/api/settings/test") {
        return new Response(JSON.stringify({ ok: true }), { status: 200 });
      }
      if (url === "/api/settings") {
        return new Response(JSON.stringify(savedSettings), { status: 200 });
      }
      return new Response(JSON.stringify({ error: "unexpected" }), { status: 500 });
    });

    const dialogRef = createRef<HTMLDialogElement>();
    const onSaved = vi.fn();

    // jsdom lacks native HTMLDialogElement.showModal / close.
    const showModal = vi.fn(function (this: HTMLDialogElement) {
      this.open = true;
    });
    const close = vi.fn(function (this: HTMLDialogElement) {
      this.open = false;
      this.dispatchEvent(new Event("close"));
    });
    Object.defineProperty(HTMLDialogElement.prototype, "showModal", {
      configurable: true,
      value: showModal,
    });
    Object.defineProperty(HTMLDialogElement.prototype, "close", {
      configurable: true,
      value: close,
    });

    render(
      <SettingsDialog
        openRequest={{ id: 1, settings }}
        dialogRef={dialogRef}
        onSaved={onSaved}
      />,
    );

    const apiKeyInput = document.getElementById("api-key") as HTMLInputElement;
    const baseUrlInput = document.getElementById("base-url") as HTMLInputElement;
    const modelInput = document.getElementById("model-name") as HTMLInputElement;
    const providerSelect = document.getElementById("ai-provider") as HTMLSelectElement;

    fireEvent.change(apiKeyInput, { target: { value: "secret-temp" } });
    fireEvent.change(providerSelect, { target: { value: "codex" } });

    expect(apiKeyInput.value).toBe("");
    expect(apiKeyInput.disabled).toBe(true);
    expect(baseUrlInput.disabled).toBe(true);
    expect(modelInput.value).toBe("codex-default");
    expect(document.getElementById("base-url-row")?.hidden).toBe(true);
    expect(document.getElementById("api-key-row")?.hidden).toBe(true);

    fireEvent.change(modelInput, { target: { value: "codex-next" } });
    fireEvent.click(screen.getByRole("button", { name: "测试连接" }));
    await waitFor(() => {
      expect(document.getElementById("settings-status")?.textContent).toBe(
        "连接成功，模型已回复。",
      );
    });

    fireEvent.click(screen.getByRole("button", { name: "保存设置" }));
    await waitFor(() => {
      expect(onSaved).toHaveBeenCalledWith(savedSettings);
    });
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});

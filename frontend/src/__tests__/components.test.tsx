import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ConversationTurnCard } from "../features/conversation/ConversationTurnCard";
import { IndexStatus } from "../shared/components/IndexStatus";
import { SettingsDialog } from "../features/settings/SettingsDialog";
import type { AnswerTurn, BookStatus } from "../shared/types/reader";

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
  const profile = { id: 4, version: "version-4", model: "vendor/chat", base_url: "https://one.example/v1", suffix: "1234" };
  function setup(models = [{ id: 1, name: "chat", provider_name: "A" }], profiles = [profile]) {
    const settings = {
      models, profiles, choice: null, label: "", updateProfile: vi.fn(),
      visible: true, show: vi.fn(), open: vi.fn(), save: vi.fn(), usable: false,
    };
    HTMLDialogElement.prototype.showModal = function () { this.open = true; };
    render(<SettingsDialog settings={settings} account={{ id: 1, username: "reader" }}
      logout={vi.fn()} error="" />);
    return settings;
  }
  const change = (label: string | RegExp, value: string) =>
    fireEvent.change(screen.getByLabelText(label), { target: { value } });

  it("keeps unsaved personal keys out of platform mode", () => {
    const settings = setup();
    change("费用来源", "personal");
    change(/个人 API Key/, "unsubmitted");
    change("费用来源", "platform");
    expect(screen.queryByLabelText("Base URL")).toBeNull();
    fireEvent.click(screen.getByText("应用设置"));
    expect(settings.save).toHaveBeenCalledWith({ model_id: 1, source: "platform" });
    change("费用来源", "personal");
    expect((screen.getByLabelText(/个人 API Key/) as HTMLInputElement).value).toBe("");
  });

  it("allows saving BYOK without any platform models, persisting only a version reference", async () => {
    const settings = setup([], []);
    const send = vi.spyOn(globalThis, "fetch").mockResolvedValue(Response.json(profile));
    change("Base URL", profile.base_url + "/");
    change("模型 ID", profile.model);
    change(/个人 API Key/, "private-key-1234");
    fireEvent.click(screen.getByText("保存并应用"));
    await waitFor(() => expect(settings.save).toHaveBeenCalledWith({ source: "personal", profile_version: profile.version }));
    expect(send.mock.calls[0][0]).toBe("/api/me/keys");
    expect(JSON.parse(String(send.mock.calls[0][1]?.body))).toEqual({
      api_key: "private-key-1234", base_url: profile.base_url, model: profile.model,
    });
  });

  it("retains a key for a model change, requires a new key after a URL change and clears drafts on switching", () => {
    setup([], [profile, { ...profile, id: 5, version: "version-5" }]);
    change("模型 ID", "new/model");
    const save = () => screen.getByText("保存并应用") as HTMLButtonElement;
    expect(save().disabled).toBe(false);
    change("Base URL", "https://two.example/v1");
    expect(save().disabled).toBe(true);
    change(/个人 API Key/, "unsubmitted");
    expect(save().disabled).toBe(false);
    change("个人配置", "5");
    expect((screen.getByLabelText(/个人 API Key/) as HTMLInputElement).value).toBe("");
    expect((screen.getByLabelText("Base URL") as HTMLInputElement).value).toBe(profile.base_url);
  });
});

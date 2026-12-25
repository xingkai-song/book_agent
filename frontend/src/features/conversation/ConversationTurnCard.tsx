import { Fragment, memo } from "react";
import type { AnswerTurn, Evidence, PassageLocation, TracePassage } from "../../shared/types/reader";
import { SEARCH_ROUTES } from "../../shared/types/reader";
import { formatToolCallSummary, parseAnswerSegments } from "./citations";

interface ConversationTurnCardProps {
  turn: AnswerTurn;
  reveal: boolean;
  onJumpTo: (passage: PassageLocation) => void;
}

function sourceLabel(item: Evidence): string {
  if (item.sources.length > 1) return "最近原文 · 检索";
  return item.sources[0] === "recent" ? "最近原文" : "检索";
}

function TraceBlock({
  label,
  items,
  onJumpTo,
}: {
  label: string;
  items: TracePassage[];
  onJumpTo: (passage: PassageLocation) => void;
}) {
  return (
    <section className="trace-block">
      <h4>
        {label}（{items.length}）
      </h4>
      {items.map((item, index) => {
        const score = typeof item.score === "number" ? ` · ${item.score.toFixed(4)}` : "";
        const line = `${item.rank ?? index + 1}. 第 ${item.chapter + 1} 节 · 块 ${item.block}${score}`;
        return (
          <button
            key={`${item.block}-${item.start}-${item.end}-${index}`}
            type="button"
            className="trace-row"
            onClick={() => onJumpTo(item)}
          >
            {line}
          </button>
        );
      })}
    </section>
  );
}

export const ConversationTurnCard = memo(function ConversationTurnCard({
  turn,
  reveal,
  onJumpTo,
}: ConversationTurnCardProps) {
  const answerSegments = parseAnswerSegments(turn.answer, turn.evidence);
  const byNumber = new Map(turn.evidence.map((item) => [item.number, item]));
  const hasSources = turn.evidence.length > 0 || turn.retrieval.calls.length > 0;

  return (
    <section className="ask-turn">
      <p className="ask-bubble answer-question">{turn.question}</p>
      <p className={`ask-bubble answer-copy${reveal ? " answer-reveal" : ""}`}>
        {answerSegments.map((segment, index) =>
          segment.type === "citation" ? (
            <button
              key={`c-${index}`}
              type="button"
              className="inline-source"
              onClick={() => onJumpTo(segment.passage)}
            >
              {segment.label}
            </button>
          ) : (
            <Fragment key={`t-${index}`}>{segment.text}</Fragment>
          ),
        )}
      </p>
      {hasSources && (
        <section className={`answer-sources${reveal ? " answer-reveal" : ""}`}>
          {turn.evidence.length > 0 && (
            <details className="evidence-list">
              <summary>送入模型的原文 · {turn.evidence.length} 段</summary>
              {turn.evidence.map((item) => (
                <details key={item.number} className="evidence-entry">
                  <summary>
                    [{item.number}] 第 {item.chapter + 1} 节 · 块 {item.block}
                    <span className="source-type">{sourceLabel(item)}</span>
                  </summary>
                  <p>{item.text}</p>
                  <button
                    type="button"
                    className="button secondary"
                    onClick={() => onJumpTo(item)}
                  >
                    定位原文
                  </button>
                </details>
              ))}
            </details>
          )}
          <details className="trace-details">
            <summary>检索详情 · 工具调用 {turn.retrieval.calls.length} 次</summary>
            {turn.retrieval.calls.map((call, callIndex) => {
              const selected = call.evidence
                .map((number) => byNumber.get(number))
                .filter((item): item is Evidence => item !== undefined);
              return (
                <details key={`${call.tool}-${callIndex}`} className="trace-search">
                  <summary>{formatToolCallSummary(call)}</summary>
                  {call.error && <p>{call.error}</p>}
                  {SEARCH_ROUTES.map(([route, routeLabel]) => {
                    const items = call.details[route];
                    if (!items) return null;
                    return (
                      <TraceBlock
                        key={route}
                        label={routeLabel}
                        items={items}
                        onJumpTo={onJumpTo}
                      />
                    );
                  })}
                  {selected.length > 0 && (
                    <TraceBlock label="送入模型的原文" items={selected} onJumpTo={onJumpTo} />
                  )}
                </details>
              );
            })}
          </details>
        </section>
      )}
    </section>
  );
});

import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useMediaQuery } from "../../shared/hooks/useMediaQuery";

export function useReaderPanels(marking: boolean, setMarking: (active: boolean) => void) {
  const mobile = useMediaQuery("(max-width: 1040px)");
  const [panels, setPanels] = useState({ directory: !mobile, assistant: !mobile, instant: false });
  const tocButton = useRef<HTMLButtonElement>(null);
  const askButton = useRef<HTMLButtonElement>(null);
  const markButton = useRef<HTMLButtonElement>(null);
  const question = useRef<HTMLTextAreaElement>(null);
  const focus = useRef<HTMLElement | null>(null);

  useLayoutEffect(() => {
    setPanels({ directory: !mobile, assistant: !mobile, instant: false });
  }, [mobile]);

  // 等待面板的 inert 属性提交后，再恢复焦点。
  useLayoutEffect(() => {
    focus.current?.focus({ preventScroll: true });
    focus.current = null;
  });

  useEffect(() => {
    function escape(event: KeyboardEvent) {
      if (event.key !== "Escape" || document.querySelector("dialog[open]")) return;
      if (marking) {
        setMarking(false);
        focus.current = markButton.current;
      } else if (mobile && (panels.directory || panels.assistant)) {
        focus.current = panels.directory ? tocButton.current : askButton.current;
        setPanels({ directory: false, assistant: false, instant: false });
      }
    }
    document.addEventListener("keydown", escape);
    return () => document.removeEventListener("keydown", escape);
  }, [marking, mobile, panels, setMarking]);

  function directory(open: boolean, instant = false) {
    setPanels({ directory: open, assistant: mobile ? false : panels.assistant, instant });
    if (!open) focus.current = tocButton.current;
  }
  function assistant(open: boolean, instant = false) {
    setPanels({ directory: mobile ? false : panels.directory, assistant: open, instant });
    focus.current = open ? question.current : askButton.current;
  }

  return { mobile, panels, tocButton, askButton, markButton, question, focus, directory, assistant, setPanels };
}

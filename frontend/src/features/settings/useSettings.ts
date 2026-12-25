import { useRef, useState } from "react";
import { fetchSettings } from "../../shared/api/client";
import { errorMessage, type Notify } from "../../shared/feedback";
import type { SettingsOpenRequest } from "./SettingsDialog";

export function useSettings(notify: Notify) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [openRequest, setOpenRequest] = useState<SettingsOpenRequest | null>(null);
  const sequence = useRef(0);

  async function open() {
    const id = ++sequence.current;
    try {
      const settings = await fetchSettings();
      if (id === sequence.current) setOpenRequest({ id, settings });
    } catch (error) {
      if (id === sequence.current) notify(errorMessage(error), true);
    }
  }

  return { open, dialogRef, openRequest, onSaved: () => notify("模型设置已保存。") };
}

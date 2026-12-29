import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../../shared/api/client";
import { errorMessage, type Notify } from "../../shared/feedback";
import type { AvailableModel, Choice, PersonalProfile } from "../../shared/types/reader";

export function useSettings(notify: Notify, userId: number) {
  const [models, setModels] = useState<AvailableModel[]>([]);
  const [profiles, setProfiles] = useState<PersonalProfile[]>([]);
  const [visible, show] = useState(false);
  const storage = "shuban-choice-" + userId;
  const [choice, select] = useState<Choice | null>(() => {
    try { return JSON.parse(localStorage.getItem(storage) || "null"); }
    catch { return null; }
  });
  const sequence = useRef(0);
  const refresh = useCallback(() => {
    const ticket = ++sequence.current;
    const failed = (e: unknown) => { if (ticket === sequence.current) notify(errorMessage(e), true); };
    void api<AvailableModel[]>("/api/models").then(catalog => {
      if (ticket !== sequence.current) return;
      setModels(catalog);
      if (catalog.length) select(previous => previous ?? { model_id: catalog[0].id, source: "platform" });
    }).catch(failed);
    void api<PersonalProfile[]>("/api/me/keys").then(items => {
      if (ticket === sequence.current) setProfiles(items);
    }).catch(failed);
  }, [notify]);
  useEffect(() => { refresh(); return () => { sequence.current++; }; }, [refresh]);

  // 选择只保存引用。配置变更或被删除后必须显式选择，不能切换付费方。
  const model = choice?.source === "platform" && models.find(m => m.id === choice.model_id);
  const profile = choice?.source === "personal" && profiles.find(p => p.version === choice.profile_version);
  const label = model ? [model.provider_name, model.name, "平台额度"].join(" · ")
    : profile && profile.model ? [new URL(profile.base_url).host, profile.model, "BYOK"].join(" · ")
    : "选择回答模型与费用来源";
  function save(next: Choice) {
    select(next);
    localStorage.setItem(storage, JSON.stringify(next));
    show(false);
    notify("模型设置已保存。");
  }
  function updateProfile(id: number, next?: PersonalProfile) {
    sequence.current++;
    setProfiles(items => {
      const rest = items.filter(item => item.id !== id);
      return next ? [...rest, next].sort((a, b) => a.id - b.id) : rest;
    });
  }
  return { visible, show, choice, models, profiles, label, usable: !!(model || (profile && profile.model)),
    save, updateProfile, open() { show(true); refresh(); } };
}

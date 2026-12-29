import { useEffect, useRef, useState } from "react";
import { post } from "../../shared/api/client";
import { errorMessage } from "../../shared/feedback";
import type { Account, Choice, PersonalProfile } from "../../shared/types/reader";
import type { useSettings } from "./useSettings";

interface Props {
  settings: ReturnType<typeof useSettings>;
  account: Account;
  logout: () => void;
  error: string;
}

export function SettingsDialog({ settings, account, logout, error }: Props) {
  const ref = useRef<HTMLDialogElement>(null);
  const { choice, models, profiles } = settings;
  const [source, setSource] = useState<Choice["source"]>(choice?.source ?? (models.length ? "platform" : "personal"));
  const [selected, choose] = useState(choice?.source === "platform" ? choice.model_id : models[0]?.id);
  const model = models.find(m => m.id === selected);
  const [busy, setBusy] = useState(false);
  useEffect(() => { ref.current?.showModal(); }, []);
  return <dialog ref={ref} onClose={() => settings.show(false)} aria-label="设置">
    <div className="pane-heading"><h2>账号与模型</h2>
      <button className="button quiet" onClick={() => settings.show(false)}>关闭</button>
    </div>
    <section className="settings-fields">
      <div className="profile-row"><strong>{account.username}</strong>
        <button className="button secondary" onClick={logout}>退出登录</button></div>
      {error && <p role="alert">{error}</p>}
      <label>费用来源<select value={source} disabled={busy}
        onChange={e => setSource(e.target.value as Choice["source"])}>
        <option value="platform">平台额度</option>
        <option value="personal">BYOK · 我的 API Key</option>
      </select></label>
      {source === "personal"
        ? <PersonalSettings settings={settings} busy={busy} setBusy={setBusy}
            initial={choice?.source === "personal"
              ? profiles.find(p => p.version === choice.profile_version) ?? profiles[0] : profiles[0]} />
        : models.length === 0 ? <p className="muted">暂无平台模型。可切换到 BYOK，自行填写模型服务。</p> : <>
          <label>回答模型<select value={model?.id ?? ""} onChange={e => choose(Number(e.target.value))}>
            {!model && <option value="">请选择模型</option>}
            {models.map(m => <option key={m.id} value={m.id}>{m.provider_name} · {m.name}</option>)}
          </select></label>
          {model && <p className="muted">之后的问题、已读证据和相关对话将发送给 {model.provider_name}。</p>}
          <button className="button primary" disabled={!model}
            onClick={() => model && settings.save({ model_id: model.id, source: "platform" })}>应用设置</button>
        </>}
    </section>
  </dialog>;
}

function PersonalSettings({ settings, initial, busy, setBusy }: {
  settings: Props["settings"]; initial?: PersonalProfile; busy: boolean; setBusy: (busy: boolean) => void;
}) {
  const [selected, select] = useState<PersonalProfile | null>();
  const current = selected === undefined ? initial : selected;
  const [url, setUrl] = useState<string>();
  const [name, setName] = useState<string>();
  const [secret, setSecret] = useState("");
  const [message, setMessage] = useState("");
  const [confirming, setConfirming] = useState(false);
  const base = url ?? current?.base_url ?? "";
  const model = name ?? current?.model ?? "";
  const normalized = base.trim().replace(/\/+$/, "");
  const changedUrl = normalized !== current?.base_url;
  const dirty = changedUrl || model.trim() !== current?.model || !!secret;
  const ready = !!normalized && !!model.trim() && (!changedUrl || !!secret.trim());

  function reset(next: PersonalProfile | null) {
    select(next);
    setUrl(undefined);
    setName(undefined);
    setSecret("");
    setMessage("");
    setConfirming(false);
  }

  function edit() {
    // 固定开始编辑时看到的版本，避免后台刷新将草稿绑定到另一份配置。
    if (selected === undefined) select(current ?? null);
    setMessage("");
    setConfirming(false);
  }

  async function act(action: "test" | "apply" | "delete") {
    let profile = current;
    setBusy(true);
    setMessage("");
    try {
      if (action === "delete" && profile) {
        await post("/api/me/keys/" + profile.id, { version: profile.version }, "DELETE");
        settings.updateProfile(profile.id);
        reset(null);
        setMessage("已删除个人配置。");
        return;
      }
      if (dirty) {
        const data = { base_url: normalized, model: model.trim(), api_key: secret.trim() || undefined };
        profile = profile
          ? await post<PersonalProfile>("/api/me/keys/" + profile.id, { ...data, version: profile.version }, "PUT")
          : await post<PersonalProfile>("/api/me/keys", data);
        settings.updateProfile(profile.id, profile);
        reset(profile);
      }
      if (!profile) return;
      if (action === "test") {
        setMessage("正在测试已保存的配置…");
        await post("/api/me/keys/" + profile.id + "/test", { version: profile.version });
        setMessage("连接成功。");
      } else {
        settings.save({ source: "personal", profile_version: profile.version });
      }
    } catch (e) { setMessage(errorMessage(e)); }
    finally { setBusy(false); }
  }

  return <>
    {!!settings.profiles.length && <label>个人配置<select value={current?.id ?? ""} disabled={busy}
      onChange={e => reset(settings.profiles.find(p => p.id === Number(e.target.value)) ?? null)}>
      {settings.profiles.map(p => <option key={p.id} value={p.id}>
        {new URL(p.base_url).host} · {p.model || "待填写模型 ID"} · {p.suffix}
      </option>)}
      <option value="">＋ 新增配置</option>
    </select></label>}
    <label>Base URL<input type="url" autoComplete="off" spellCheck={false} maxLength={500}
      placeholder="https://api.example.com/v1" disabled={busy} value={base}
      onChange={e => { edit(); setUrl(e.target.value); setSecret(""); }} /></label>
    <label>模型 ID<input autoComplete="off" spellCheck={false} maxLength={200}
      placeholder="填写供应商提供的模型 ID" disabled={busy} value={model}
      onChange={e => { edit(); setName(e.target.value); }} /></label>
    <label>个人 API Key {current && !changedUrl && "· 已保存尾号 " + current.suffix}
      <input type="password" autoComplete="off" maxLength={2000} disabled={busy} value={secret}
        placeholder={!current ? "粘贴密钥" : changedUrl ? "地址已变化，请重新填写密钥" : "留空保留原密钥"}
        onChange={e => { edit(); setSecret(e.target.value); }} /></label>
    <p className="muted">使用兼容 Chat Completions 的公网 HTTPS 服务，系统会自动追加 /chat/completions。
      提问时，问题、已读证据和相关对话会发送到该地址，费用由你的密钥承担。</p>
    <div className="settings-actions">
      {current && <button className="button quiet" disabled={busy} onClick={() =>
        confirming ? act("delete") : setConfirming(true)}>{confirming ? "确认删除" : "删除配置"}</button>}
      <button className="button secondary" disabled={busy || !ready}
        onClick={() => act("test")}>{dirty ? "保存并测试" : "测试连接"}</button>
      <button className="button primary" disabled={busy || !ready}
        onClick={() => act("apply")}>{dirty ? "保存并应用" : "应用设置"}</button>
    </div>
    <p className="muted">测试只发送固定短消息，每天限 20 次，可能产生费用。连接失败时不会改用平台额度。</p>
    {message && <p className="feedback" role="status">{message}</p>}
  </>;
}

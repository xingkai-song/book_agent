import { useEffect, useRef, useState } from "react";
import { api, post, setAccount } from "../shared/api/client";
import type { Account } from "../shared/types/reader";
import { errorMessage } from "../shared/feedback";
import { App } from "./App";

export function Session() {
  const bus = useRef<BroadcastChannel | null>(null);
  const [me, setMe] = useState<Account | null>();
  const [join, setJoin] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  function switchTo(next: Account | null) {
    setAccount(next?.id ?? null);
    setMe(next);
    setError("");
    document.title = "书伴";
  }
  useEffect(() => {
    let alive = true;
    const end = () => switchTo(null);
    const channel = typeof BroadcastChannel === "function" ? new BroadcastChannel("shuban-account") : null;
    bus.current = channel;
    if (channel) channel.onmessage = end;
    window.addEventListener("session-ended", end);
    api<Account>("/api/me").then(user => { if (alive) switchTo(user); },
      () => { if (alive) end(); });
    return () => { alive = false; window.removeEventListener("session-ended", end); channel?.close(); };
  }, []);

  async function auth(action: string, body: object) {
    setBusy(true);
    try {
      const next = await post<Account>("/api/auth/" + action, body);
      switchTo(action === "logout" ? null : next);
      bus.current?.postMessage("changed");
      setJoin(false);
    } catch (e) { setError(errorMessage(e)); }
    finally { setBusy(false); }
  }

  if (me === undefined) return <main className="auth">正在打开书架…</main>;
  if (me) return <App key={me.id} account={me} logout={() => auth("logout", {})} error={error} />;
  return <main className="auth">
    <form className="settings-fields" onSubmit={event => {
      event.preventDefault();
      void auth(join ? "register" : "login", Object.fromEntries(new FormData(event.currentTarget)));
    }}>
      <div className="brand"><span className="brand-mark" />书伴</div>
      <h1>{join ? "接受邀请" : "登录我的书架"}</h1>
      <label>用户名<input name="username" autoComplete="username" required maxLength={150} /></label>
      <label>密码<input name="password" type="password" autoComplete={join ? "new-password" : "current-password"} required /></label>
      {join && <label>邀请码<input name="invite" required autoComplete="off" /></label>}
      {error && <p className="error-text" role="alert">{error}</p>}
      <button className="button primary" disabled={busy}>{join ? "注册并登录" : "登录"}</button>
      <button className="button quiet" type="button" onClick={() => { setJoin(!join); setError(""); }}>
        {join ? "已有账号，去登录" : "使用邀请码注册"}
      </button>
    </form>
  </main>;
}

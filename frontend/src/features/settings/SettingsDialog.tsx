import { useEffect, useRef, useState } from "react";
import { saveSettings, testSettings } from "../../shared/api/client";
import type { FeedbackMessage, Provider, PublicSettings, SettingsInput } from "../../shared/types/reader";

const PROVIDER_HINTS: Record<Provider, string> = {
  openai: "使用支持 Chat Completions 的服务。更换地址时请重新填写密钥。",
  codex: "使用本机 Codex 登录。首次使用请在终端运行 codex login。",
  antigravity: "使用本机 agy 登录。首次使用请运行 agy login，用 agy models 查看可用模型。CLI 可能保留会话记录。",
};

const EMPTY_STATUS: FeedbackMessage = { message: "", error: false };

export interface SettingsOpenRequest {
  id: number;
  settings: PublicSettings;
}

interface SettingsDialogProps {
  openRequest: SettingsOpenRequest | null;
  dialogRef: React.RefObject<HTMLDialogElement | null>;
  onSaved: (settings: PublicSettings) => void;
}

export function SettingsDialog({ openRequest, dialogRef, onSaved }: SettingsDialogProps) {
  const formRef = useRef<HTMLFormElement | null>(null);
  const revisionRef = useRef(0);
  const lastOpenIdRef = useRef(-1);

  const [settings, setSettings] = useState<PublicSettings | null>(null);
  const [provider, setProvider] = useState<Provider>("openai");
  const [baseUrl, setBaseUrl] = useState("");
  const [model, setModel] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [clearKey, setClearKey] = useState(false);
  const [status, setStatus] = useState<FeedbackMessage>(EMPTY_STATUS);
  const [testing, setTesting] = useState(false);
  const [saving, setSaving] = useState(false);

  const clearConnectionStatus = () => {
    revisionRef.current += 1;
    setStatus(EMPTY_STATUS);
  };

  const applyProfile = (currentSettings: PublicSettings, nextProvider: Provider) => {
    const profile = currentSettings.profiles[nextProvider];
    setProvider(nextProvider);
    setBaseUrl(profile.base_url);
    setModel(profile.model);
    // 换服务时清空密码框，未提交的密钥不能带到另一家服务。
    setApiKey("");
    setClearKey(false);
    clearConnectionStatus();
  };

  useEffect(() => {
    if (!openRequest || openRequest.id === lastOpenIdRef.current) return;
    lastOpenIdRef.current = openRequest.id;
    setSettings(openRequest.settings);
    applyProfile(openRequest.settings, openRequest.settings.provider);
    const dialog = dialogRef.current;
    if (dialog && !dialog.open) {
      dialog.showModal();
    }
  }, [openRequest, dialogRef]);

  const compatible = provider === "openai";
  const profile = settings?.profiles[provider];
  const hasApiKey = Boolean(profile?.has_api_key);

  const currentInput = (): SettingsInput => ({
    provider,
    base_url: baseUrl,
    model,
    api_key: apiKey,
    clear_key: clearKey,
  });

  const handleProviderChange = (event: React.ChangeEvent<HTMLSelectElement>) => {
    const nextProvider = event.target.value as Provider;
    if (settings) {
      applyProfile(settings, nextProvider);
    } else {
      setProvider(nextProvider);
      setApiKey("");
      setClearKey(false);
      clearConnectionStatus();
    }
  };

  const handleFormInput = () => {
    clearConnectionStatus();
  };

  const handleDialogClose = () => {
    clearConnectionStatus();
    setApiKey("");
  };

  const handleTestConnection = async () => {
    if (!formRef.current?.reportValidity()) return;
    const revision = ++revisionRef.current;
    setTesting(true);
    setStatus({ message: "正在测试连接…", error: false });
    try {
      await testSettings(currentInput());
      if (revision === revisionRef.current) {
        setStatus({ message: "连接成功，模型已回复。", error: false });
      }
    } catch (error) {
      if (revision === revisionRef.current) {
        setStatus({
          message: error instanceof Error ? error.message : "请求未能完成。",
          error: true,
        });
      }
    } finally {
      setTesting(false);
    }
  };

  const handleSave = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    clearConnectionStatus();
    setSaving(true);
    try {
      const saved = await saveSettings(currentInput());
      setSettings(saved);
      setApiKey("");
      dialogRef.current?.close();
      onSaved(saved);
    } catch (error) {
      setStatus({
        message: error instanceof Error ? error.message : "请求未能完成。",
        error: true,
      });
    } finally {
      setSaving(false);
    }
  };

  return (
    <dialog
      ref={dialogRef}
      id="settings-dialog"
      aria-labelledby="settings-title"
      onClose={handleDialogClose}
    >
      <form
        ref={formRef}
        id="settings-form"
        className="settings-form"
        onInput={handleFormInput}
        onSubmit={handleSave}
      >
        <div className="pane-heading">
          <h2 id="settings-title">AI 设置</h2>
          <button
            className="button quiet"
            id="settings-close"
            type="button"
            onClick={() => dialogRef.current?.close()}
          >
            关闭
          </button>
        </div>
        <div className="settings-fields">
          <label>
            AI 服务
            <select
              id="ai-provider"
              aria-describedby="provider-hint"
              value={provider}
              onChange={handleProviderChange}
            >
              <option value="openai">OpenAI 兼容接口</option>
              <option value="codex">Codex SDK</option>
              <option value="antigravity">Antigravity CLI</option>
            </select>
          </label>
          <p id="provider-hint" className="muted">
            {PROVIDER_HINTS[provider]}
          </p>
          <label id="base-url-row" hidden={!compatible}>
            Base URL
            <input
              id="base-url"
              type="url"
              placeholder="https://api.openai.com/v1"
              required
              disabled={!compatible}
              value={baseUrl}
              onChange={(event) => setBaseUrl(event.target.value)}
            />
          </label>
          <label>
            模型名
            <input
              id="model-name"
              type="text"
              maxLength={200}
              placeholder={compatible ? "服务商提供的模型 ID" : "留空使用本机默认模型"}
              value={model}
              onChange={(event) => setModel(event.target.value)}
            />
          </label>
          <label id="api-key-row" hidden={!compatible}>
            API Key
            <input
              id="api-key"
              type="password"
              maxLength={2000}
              autoComplete="off"
              disabled={!compatible}
              placeholder={hasApiKey ? "已保存，留空沿用" : "输入服务密钥"}
              value={apiKey}
              onChange={(event) => setApiKey(event.target.value)}
            />
          </label>
          <label className="check-row" id="clear-key-row" hidden={!hasApiKey}>
            <input
              id="clear-key"
              type="checkbox"
              checked={clearKey}
              onChange={(event) => setClearKey(event.target.checked)}
            />
            清除已保存的 API Key
          </label>
          <p className="muted">
            提问会将已读片段、问题和相关对话发送给所选服务。测试连接只发送一条测试消息。
          </p>
          <p
            id="settings-status"
            className="feedback"
            role="status"
            hidden={!status.message}
            data-error={String(status.error)}
          >
            {status.message}
          </p>
          <div className="settings-actions">
            <button
              className="button secondary"
              id="test-connection"
              type="button"
              disabled={testing}
              onClick={handleTestConnection}
            >
              测试连接
            </button>
            <button
              className="button primary"
              id="save-settings"
              type="submit"
              disabled={saving}
            >
              保存设置
            </button>
          </div>
        </div>
      </form>
    </dialog>
  );
}

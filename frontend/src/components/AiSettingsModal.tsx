import React, { useEffect, useState } from "react";
import { api } from "../api/client";

interface Props {
  open: boolean;
  onClose: () => void;
}

export const AiSettingsModal: React.FC<Props> = ({ open, onClose }) => {
  const [presets, setPresets] = useState<Record<string, Record<string, string>>>({});
  const [selectedPreset, setSelectedPreset] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [maskedKey, setMaskedKey] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [chatModel, setChatModel] = useState("");
  const [vlmModel, setVlmModel] = useState("");
  const [asrModel, setAsrModel] = useState("");
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!open) return;
    api.getAiSettings().then((d) => {
      setPresets(d.presets || {});
      setMaskedKey(d.masked_api_key || "");
      setBaseUrl(d.base_url);
      setChatModel(d.chat_model);
      setVlmModel(d.vlm_model);
      setAsrModel(d.asr_model);
      const firstKey = Object.keys(d.presets || {})[0] || "";
      setSelectedPreset(firstKey);
    });
  }, [open]);

  if (!open) return null;

  const handlePresetChange = (name: string) => {
    setSelectedPreset(name);
    const p = presets[name];
    if (p) {
      if (p.base_url !== undefined) setBaseUrl(p.base_url);
      if (p.chat_model !== undefined) setChatModel(p.chat_model);
      if (p.vlm_model !== undefined) setVlmModel(p.vlm_model);
      if (p.asr_model !== undefined) setAsrModel(p.asr_model);
    }
  };

  const payload = {
    api_key: apiKey,
    base_url: baseUrl,
    chat_model: chatModel,
    vlm_model: vlmModel,
    asr_model: asrModel,
  };

  const handleTest = async () => {
    setBusy(true);
    setMsg("正在测试连接...");
    try {
      const res = await api.testAiSettings(payload);
      setMsg(res.ok ? `✅ ${res.message}` : `❌ ${res.message}`);
    } catch (e) {
      setMsg(`❌ ${(e as Error).message}`);
    } finally {
      setBusy(false);
    }
  };

  const handleSave = async () => {
    setBusy(true);
    try {
      await api.saveAiSettings(payload);
      setMsg("✅ 已保存大模型配置！");
      setTimeout(onClose, 600);
    } catch (e) {
      setMsg(`❌ ${(e as Error).message}`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-box" onClick={(e) => e.stopPropagation()}>
        <h3 style={{ marginTop: 0 }}>🤖 AI 模型服务设置</h3>
        <p style={{ color: "var(--text-muted)", fontSize: 13 }}>
          留空 API Key 时系统自动运行离线确定性引擎；配置后将启用云端视觉理解（VLM）、语音转写（ASR）与大模型叙事重排。
        </p>

        <div style={{ display: "grid", gap: 10 }}>
          <label>
            <div style={{ fontSize: 12, color: "var(--text-muted)" }}>服务商预设</div>
            <select className="select" value={selectedPreset} onChange={(e) => handlePresetChange(e.target.value)}>
              {Object.keys(presets).map((k) => (
                <option key={k} value={k}>{k}</option>
              ))}
            </select>
          </label>
          <label>
            <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
              API Key {maskedKey ? `（当前已保存：${maskedKey}，不改可留空）` : ""}
            </div>
            <input className="input" type="password" placeholder="sk-..." value={apiKey} onChange={(e) => setApiKey(e.target.value)} />
          </label>
          <label>
            <div style={{ fontSize: 12, color: "var(--text-muted)" }}>Base URL</div>
            <input className="input" value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} />
          </label>
          <label>
            <div style={{ fontSize: 12, color: "var(--text-muted)" }}>文本编排模型（Chat）</div>
            <input className="input" value={chatModel} onChange={(e) => setChatModel(e.target.value)} />
          </label>
          <label>
            <div style={{ fontSize: 12, color: "var(--text-muted)" }}>视觉理解模型（VLM）</div>
            <input className="input" value={vlmModel} onChange={(e) => setVlmModel(e.target.value)} />
          </label>
          <label>
            <div style={{ fontSize: 12, color: "var(--text-muted)" }}>语音转写模型（ASR）</div>
            <input className="input" value={asrModel} onChange={(e) => setAsrModel(e.target.value)} />
          </label>
        </div>

        {msg && <div style={{ marginTop: 12, fontSize: 13 }}>{msg}</div>}

        <div style={{ display: "flex", justifyContent: "flex-end", gap: 10, marginTop: 18 }}>
          <button className="btn" onClick={handleTest} disabled={busy}>测试连接</button>
          <button className="btn" onClick={onClose}>关闭</button>
          <button className="btn btn-primary" onClick={handleSave} disabled={busy}>保存配置</button>
        </div>
      </div>
    </div>
  );
};

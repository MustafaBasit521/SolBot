import { useEffect, useRef, useState, type FormEvent } from "react";
import { useNavigate, useParams } from "react-router-dom";
import {
  ApiError,
  createConversation,
  listConversations,
  listMessages,
  renameConversation,
  requestCounsellorContact,
  sendChatMessage,
} from "../api/client";
import type { ChatCrisis, ChatResponse, Conversation, Message } from "../api/types";
import { BackArrow } from "../components/BackArrow";
import { BottomNav } from "../components/BottomNav";
import { GroundingSOS } from "../components/GroundingSOS";
import { HelplineList } from "../components/HelplineList";
import { RESEARCH_FEATURES_ENABLED } from "../lib/features";
import "./ChatPage.css";

const CRISIS_RISK_THRESHOLD = 3;

export function ChatPage() {
  const { conversationId } = useParams<{ conversationId: string }>();
  const navigate = useNavigate();

  const [messages, setMessages] = useState<Message[]>([]);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [draft, setDraft] = useState("");
  const [isLoading, setIsLoading] = useState(true);
  const [isSending, setIsSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Full result of the last chat turn -- drives both the compact mono
  // signals line (mobile/tablet) and the richer session-context panel
  // (desktop). One source of truth instead of duplicating fields.
  const [lastResult, setLastResult] = useState<ChatResponse | null>(null);
  // Populated both from the just-received turn (below) and, on load, from
  // the history endpoint's per-message risk_level -- a safety reply now
  // renders correctly even after a reload, not just within the session it
  // occurred in.
  const [safetyMessageIds, setSafetyMessageIds] = useState<Set<string>>(new Set());
  // Crisis details for safety replies received live in this session, keyed
  // by the reply's message id. A reloaded safety card still shows the
  // helplines (fetched from config) but not the counsellor offer, which
  // needs the risk record id from the live response.
  const [crisisByMessage, setCrisisByMessage] = useState<
    Record<string, { crisis: ChatCrisis; conversationId: string }>
  >({});
  const [contactChoice, setContactChoice] = useState<
    Record<string, "sending" | "yes" | "no" | "error">
  >({});
  // Only set for a message that was JUST sent in this session -- never
  // re-derived from history on load, since the grounding overlay is a
  // live, in-the-moment intervention, not something to replay on reload.
  const [showGrounding, setShowGrounding] = useState(false);
  const [editingTitleId, setEditingTitleId] = useState<string | null>(null);
  const [titleDraft, setTitleDraft] = useState("");
  const bottomRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!conversationId) return;
    setLastResult(null);

    // Not yet a real conversation -- nothing to fetch. It's only
    // created in the backend once the user actually sends a message
    // (see handleSend), so this never leaves an empty entry behind.
    if (conversationId === "new") {
      setMessages([]);
      setIsLoading(false);
      return;
    }

    listMessages(conversationId)
      .then((msgs) => {
        setMessages(msgs);
        // A risk-assessed user message sits immediately before the fixed
        // safety-override reply it triggered -- flag that following
        // assistant message, not the user message carrying the score.
        const flagged = new Set<string>();
        msgs.forEach((m, i) => {
          const next = msgs[i + 1];
          if (m.risk_level != null && m.risk_level >= CRISIS_RISK_THRESHOLD && next) {
            flagged.add(next.id);
          }
        });
        if (flagged.size > 0) {
          setSafetyMessageIds((prev) => new Set([...prev, ...flagged]));
        }
      })
      .catch(() => setError("Couldn't load this conversation."))
      .finally(() => setIsLoading(false));
  }, [conversationId]);

  useEffect(() => {
    listConversations().then(setConversations);
  }, [conversationId]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  function handleNewConversation() {
    navigate("/chat/new");
  }

  function startEditingTitle(c: Conversation) {
    setEditingTitleId(c.id);
    setTitleDraft(c.title ?? "");
  }

  async function saveTitle(id: string) {
    const title = titleDraft.trim();
    setEditingTitleId(null);
    if (!title) return;

    const previous = conversations;
    setConversations((prev) => prev.map((c) => (c.id === id ? { ...c, title } : c)));
    try {
      await renameConversation(id, title);
    } catch {
      setConversations(previous);
      setError("Couldn't rename that conversation.");
    }
  }

  // The student said yes. Nothing is sent unless they tap this (rule 6).
  async function handleContactYes(messageId: string) {
    const entry = crisisByMessage[messageId];
    if (!entry) return;
    setContactChoice((prev) => ({ ...prev, [messageId]: "sending" }));
    try {
      await requestCounsellorContact(entry.conversationId, entry.crisis.risk_record_id);
      setContactChoice((prev) => ({ ...prev, [messageId]: "yes" }));
    } catch {
      setContactChoice((prev) => ({ ...prev, [messageId]: "error" }));
    }
  }

  async function handleSend(event: FormEvent) {
    event.preventDefault();
    if (!draft.trim() || !conversationId) return;

    const content = draft.trim();
    setDraft("");
    setError(null);
    setIsSending(true);

    const optimisticUserMessage: Message = {
      id: `pending-${Date.now()}`,
      conversation_id: conversationId,
      role: "user",
      content,
      created_at: new Date().toISOString(),
      risk_level: null,
    };
    setMessages((prev) => [...prev, optimisticUserMessage]);

    try {
      // The conversation doesn't exist server-side yet on a fresh
      // "new" chat -- create it now, on the first real message, then
      // swap the URL to its real id without disturbing what's already
      // on screen.
      let targetId = conversationId;
      if (targetId === "new") {
        const conversation = await createConversation();
        targetId = conversation.id;
      }

      const result = await sendChatMessage(targetId, content);
      setMessages((prev) => [...prev, result.reply]);
      if (result.risk.risk_level >= CRISIS_RISK_THRESHOLD) {
        setSafetyMessageIds((prev) => new Set(prev).add(result.reply.id));
        if (result.crisis) {
          const crisis = result.crisis;
          setCrisisByMessage((prev) => ({
            ...prev,
            [result.reply.id]: { crisis, conversationId: targetId },
          }));
        }
        setShowGrounding(true);
      }
      setLastResult(result);

      if (targetId !== conversationId) {
        navigate(`/chat/${targetId}`, { replace: true });
      }
    } catch (err) {
      setMessages((prev) => prev.filter((m) => m.id !== optimisticUserMessage.id));
      setDraft(content);
      setError(err instanceof ApiError ? err.message : "Lumen couldn't reply right now.");
    } finally {
      setIsSending(false);
    }
  }

  const signalTags = lastResult
    ? [lastResult.emotion.primary_emotion, ...lastResult.emotion.secondary_emotions.slice(0, 2).map((s) => s.label)]
    : [];

  return (
    <div className="chat-page">
      <header className="chat-header">
        <button className="chat-back" onClick={() => navigate("/")}>
          <BackArrow /> Home
        </button>
        <div className="chat-header-center">
          <h1 className="chat-heading">Lumen</h1>
          <p className="chat-subtitle">Supportive conversation · not clinical care</p>
        </div>
        <div className="chat-header-spacer" aria-hidden="true" />
      </header>

      <aside className="chat-sidebar">
        <h2 className="chat-sidebar-heading">Lumen</h2>
        <button className="chat-new-conversation" onClick={handleNewConversation}>
          New conversation
        </button>
        <p className="chat-sidebar-section">Conversations</p>
        <ul className="chat-sidebar-list">
          {conversations.map((c) =>
            editingTitleId === c.id ? (
              <li key={c.id}>
                <input
                  className="chat-sidebar-title-input"
                  autoFocus
                  value={titleDraft}
                  onChange={(e) => setTitleDraft(e.target.value)}
                  onBlur={() => saveTitle(c.id)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") saveTitle(c.id);
                    if (e.key === "Escape") setEditingTitleId(null);
                  }}
                  maxLength={255}
                />
              </li>
            ) : (
              <li key={c.id} className="chat-sidebar-item-row">
                <button
                  className={`chat-sidebar-item ${c.id === conversationId ? "active" : ""}`}
                  onClick={() => navigate(`/chat/${c.id}`)}
                >
                  {c.title ?? "Untitled conversation"}
                </button>
                <button
                  className="chat-sidebar-rename"
                  onClick={() => startEditingTitle(c)}
                  aria-label="Rename conversation"
                  title="Rename conversation"
                >
                  ✎
                </button>
              </li>
            ),
          )}
        </ul>
        <button className="chat-sidebar-link" onClick={() => navigate("/patterns")}>
          Your patterns
        </button>
        <button className="chat-sidebar-link" onClick={() => navigate("/settings")}>
          Settings
        </button>
      </aside>

      <div className="chat-main">
        <div className="chat-thread">
          {isLoading && messages.length === 0 && (
            <p className="chat-muted">Loading conversation...</p>
          )}
          {messages.map((m) =>
            safetyMessageIds.has(m.id) ? (
              <div key={m.id} className="chat-safety-card">
                <p className="chat-safety-eyebrow">Support mode</p>
                <h2 className="chat-safety-heading">Let's pause for a moment</h2>
                <p className="chat-safety-body">{m.content}</p>
                <HelplineList resources={crisisByMessage[m.id]?.crisis.resources} />
                {crisisByMessage[m.id] && (
                  <CounsellorOffer
                    choice={contactChoice[m.id]}
                    onYes={() => handleContactYes(m.id)}
                    onNo={() => setContactChoice((prev) => ({ ...prev, [m.id]: "no" }))}
                  />
                )}
              </div>
            ) : (
              <div
                key={m.id}
                className={`chat-bubble ${
                  m.role === "user" ? "chat-bubble-user" : "chat-bubble-assistant"
                }`}
              >
                {m.content}
              </div>
            ),
          )}
          {isSending && <p className="chat-muted">Lumen is thinking...</p>}
          <div ref={bottomRef} />
        </div>

        {lastResult && (
          <p className="chat-signals">
            {lastResult.emotion.primary_emotion} · risk level {lastResult.risk.risk_level}
            {lastResult.strategies.length ? ` · ${lastResult.strategies.join(", ")}` : ""}
          </p>
        )}
        {error && <p className="chat-error">{error}</p>}

        <div className="chat-suggestions">
          {["How am I feeling?", "I'm not sure where to start", "I'm not okay"].map((s) => (
            <button
              key={s}
              type="button"
              className="chat-suggestion-chip"
              onClick={() => setDraft(s)}
              disabled={isSending}
            >
              {s}
            </button>
          ))}
        </div>

        <form onSubmit={handleSend} className="chat-form">
          <input
            className="chat-input"
            type="text"
            placeholder="Write what's on your mind"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            disabled={isSending}
          />
          <button className="chat-send" type="submit" disabled={isSending || !draft.trim()}>
            Send
          </button>
        </form>

        <BottomNav />
      </div>

      <aside className="chat-context">
        <p className="chat-context-title">Session context</p>

        <div className="chat-context-card">
          <p className="chat-context-card-title">Signals in this conversation</p>
          {signalTags.length > 0 ? (
            <>
              <div className="chat-context-tags">
                {signalTags.map((tag) => (
                  <span className="chat-context-tag" key={tag}>
                    {tag.toUpperCase()}
                  </span>
                ))}
              </div>
              <p className="chat-context-note">
                Descriptive tags drawn from your wording. Not a clinical measure.
              </p>
            </>
          ) : (
            <p className="chat-context-note">
              Signals will appear here once you've said something.
            </p>
          )}
        </div>

        <div className="chat-context-card">
          <p className="chat-context-card-title">Lumen remembers</p>
          <p className="chat-context-note">
            Long-term memory across conversations is still in development.
          </p>
        </div>

        <div className="chat-context-card chat-context-card-safety">
          <p className="chat-context-card-title">Safety monitoring active</p>
          <p className="chat-context-note">
            If language suggests risk to your immediate wellbeing, Lumen pauses the conversation and
            shows support options.
          </p>
        </div>

        {RESEARCH_FEATURES_ENABLED && (
          <div className="chat-context-card">
            <p className="chat-context-card-title">Environmental thread</p>
            <p className="chat-context-note">This feature is still in development.</p>
          </div>
        )}
      </aside>

      {showGrounding && <GroundingSOS onClose={() => setShowGrounding(false)} />}
    </div>
  );
}

function CounsellorOffer({
  choice,
  onYes,
  onNo,
}: {
  choice: "sending" | "yes" | "no" | "error" | undefined;
  onYes: () => void;
  onNo: () => void;
}) {
  if (choice === "yes") {
    return (
      <p className="chat-safety-offer-done">
        Your request has been recorded, and a counsellor will follow up. Until then, the helplines
        above are there any time.
      </p>
    );
  }
  return (
    <div className="chat-safety-offer">
      <p className="chat-safety-offer-question">Would you like a counsellor to contact you?</p>
      {choice === "no" && (
        <p className="chat-safety-offer-note">
          That's okay. You can change your mind at any time.
        </p>
      )}
      {choice === "error" && (
        <p className="chat-safety-offer-note">
          That didn't go through. Please try again, or call one of the helplines above.
        </p>
      )}
      <div className="chat-safety-offer-actions">
        <button className="chat-safety-yes" onClick={onYes} disabled={choice === "sending"}>
          {choice === "sending" ? "Sending..." : "Yes, please contact me"}
        </button>
        {choice !== "no" && (
          <button className="chat-safety-no" onClick={onNo} disabled={choice === "sending"}>
            No, thanks
          </button>
        )}
      </div>
    </div>
  );
}

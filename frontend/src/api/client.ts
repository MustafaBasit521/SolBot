import type {
  CheckIn,
  ChatResponse,
  CrisisResource,
  Conversation,
  EmotionalTheme,
  Goal,
  GroundingSession,
  JournalEntry,
  Message,
  MoodTrendPoint,
  User,
} from "./types";

const BASE_URL = import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8123/api";

const TOKEN_KEY = "solbot_token";

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string): void {
  localStorage.setItem(TOKEN_KEY, token);
}

export function clearToken(): void {
  localStorage.removeItem(TOKEN_KEY);
}

class ApiError extends Error {
  status: number;

  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const token = getToken();
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(options.headers as Record<string, string>),
  };
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }

  const response = await fetch(`${BASE_URL}${path}`, { ...options, headers });

  if (!response.ok) {
    let detail = response.statusText;
    try {
      const body = await response.json();
      detail = body.detail ?? detail;
    } catch {
      // response had no JSON body -- fall back to statusText
    }
    throw new ApiError(response.status, detail);
  }

  if (response.status === 204) {
    return undefined as T;
  }

  return response.json() as Promise<T>;
}

export { ApiError };

export function registerUser(email: string, password: string, displayName?: string): Promise<User> {
  return request<User>("/users", {
    method: "POST",
    body: JSON.stringify({ email, password, display_name: displayName ?? null }),
  });
}

export async function login(email: string, password: string): Promise<string> {
  const { access_token } = await request<{ access_token: string; token_type: string }>(
    "/auth/login",
    { method: "POST", body: JSON.stringify({ email, password }) },
  );
  return access_token;
}

export function getMe(): Promise<User> {
  return request<User>("/users/me");
}

export function listConversations(): Promise<Conversation[]> {
  return request<Conversation[]>("/conversations");
}

export function createConversation(title?: string): Promise<Conversation> {
  return request<Conversation>("/conversations", {
    method: "POST",
    body: JSON.stringify({ title: title ?? null }),
  });
}

export function getConversation(id: string): Promise<Conversation> {
  return request<Conversation>(`/conversations/${id}`);
}

export function listMessages(conversationId: string): Promise<Message[]> {
  return request<Message[]>(`/conversations/${conversationId}/messages`);
}

export function deleteConversation(conversationId: string): Promise<void> {
  return request<void>(`/conversations/${conversationId}`, { method: "DELETE" });
}

export function renameConversation(conversationId: string, title: string): Promise<Conversation> {
  return request<Conversation>(`/conversations/${conversationId}`, {
    method: "PATCH",
    body: JSON.stringify({ title }),
  });
}

export function deleteAccount(): Promise<void> {
  return request<void>("/users/me", { method: "DELETE" });
}

export function exportMyData(): Promise<unknown> {
  return request<unknown>("/users/me/export");
}

export function sendChatMessage(conversationId: string, content: string): Promise<ChatResponse> {
  return request<ChatResponse>(`/conversations/${conversationId}/chat`, {
    method: "POST",
    body: JSON.stringify({ content }),
  });
}

// Public endpoint (no login needed) -- the Crisis Help page must work
// signed out. Numbers are never hard-coded in the frontend.
export function getCrisisResources(): Promise<CrisisResource[]> {
  return request<CrisisResource[]>("/crisis-resources");
}

// Sent ONLY when the student taps "Yes" to the counsellor offer.
export function requestCounsellorContact(
  conversationId: string,
  riskRecordId: string,
): Promise<{ risk_record_id: string; contact_requested: boolean }> {
  return request(`/conversations/${conversationId}/risk-records/${riskRecordId}/contact-request`, {
    method: "POST",
  });
}

export interface CheckInInput {
  mood: number;
  stress: number;
  energy: number;
  social_connection: number;
  overall_wellbeing: number;
}

export function createCheckIn(payload: CheckInInput): Promise<CheckIn> {
  return request<CheckIn>("/check-ins", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function listCheckIns(days?: number): Promise<CheckIn[]> {
  return request<CheckIn[]>(`/check-ins${days ? `?days=${days}` : ""}`);
}

export function getMoodTrend(days = 14): Promise<MoodTrendPoint[]> {
  return request<MoodTrendPoint[]>(`/insights/mood-trend?days=${days}`);
}

export function getEmotionalThemes(days = 14, limit = 6): Promise<EmotionalTheme[]> {
  return request<EmotionalTheme[]>(`/insights/emotional-themes?days=${days}&limit=${limit}`);
}

export interface JournalEntryInput {
  title: string | null;
  content: string;
}

export function listJournalEntries(): Promise<JournalEntry[]> {
  return request<JournalEntry[]>("/journal");
}

export function createJournalEntry(payload: JournalEntryInput): Promise<JournalEntry> {
  return request<JournalEntry>("/journal", { method: "POST", body: JSON.stringify(payload) });
}

export function updateJournalEntry(
  id: string,
  payload: JournalEntryInput,
): Promise<JournalEntry> {
  return request<JournalEntry>(`/journal/${id}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export function deleteJournalEntry(id: string): Promise<void> {
  return request<void>(`/journal/${id}`, { method: "DELETE" });
}

export function listGoals(): Promise<Goal[]> {
  return request<Goal[]>("/goals");
}

export function createGoal(title: string): Promise<Goal> {
  return request<Goal>("/goals", { method: "POST", body: JSON.stringify({ title }) });
}

export function toggleGoalToday(id: string): Promise<{ done_today: boolean }> {
  return request<{ done_today: boolean }>(`/goals/${id}/toggle`, { method: "POST" });
}

export function deleteGoal(id: string): Promise<void> {
  return request<void>(`/goals/${id}`, { method: "DELETE" });
}

export function createGroundingSession(preIntensity: number): Promise<GroundingSession> {
  return request<GroundingSession>("/grounding-sessions", {
    method: "POST",
    body: JSON.stringify({ pre_intensity: preIntensity }),
  });
}

export function completeGroundingSession(
  id: string,
  postIntensity: number | null,
  completed: boolean,
): Promise<GroundingSession> {
  return request<GroundingSession>(`/grounding-sessions/${id}`, {
    method: "PATCH",
    body: JSON.stringify({ post_intensity: postIntensity, completed }),
  });
}

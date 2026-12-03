import { useEffect, useState } from "react";
import { getCrisisResources } from "../api/client";
import type { CrisisResource } from "../api/types";
import "./HelplineList.css";

// One fetch per page load, shared by every HelplineList on screen.
let cached: Promise<CrisisResource[]> | null = null;
function loadResources(): Promise<CrisisResource[]> {
  if (!cached) {
    cached = getCrisisResources().catch((err) => {
      cached = null; // allow a retry next time
      throw err;
    });
  }
  return cached;
}

interface Props {
  /** Use these instead of fetching (e.g. the list sent with a chat reply). */
  resources?: CrisisResource[];
  compact?: boolean;
}

/**
 * Tap-to-call helplines. The numbers come ONLY from the backend config
 * (core/crisis_resources.py) -- never hard-code one here (safety rule 3).
 * Unverified numbers are labelled as such until the team confirms them.
 */
export function HelplineList({ resources, compact = false }: Props) {
  const [fetched, setFetched] = useState<CrisisResource[] | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    if (resources) return;
    let cancelled = false;
    loadResources()
      .then((r) => !cancelled && setFetched(r))
      .catch(() => !cancelled && setFailed(true));
    return () => {
      cancelled = true;
    };
  }, [resources]);

  const list = resources ?? fetched;

  if (!list) {
    return (
      <p className="helpline-status">
        {failed
          ? "Couldn't load helpline numbers. If you are in immediate danger, call your local emergency number now."
          : "Loading helplines..."}
      </p>
    );
  }

  return (
    <ul className={`helpline-list ${compact ? "helpline-list-compact" : ""}`}>
      {list.map((r) => (
        <li key={r.name} className="helpline-item">
          <a className="helpline-call" href={`tel:${r.dial}`}>
            <span className="helpline-name">{r.name}</span>
            <span className="helpline-number">{r.number}</span>
          </a>
          {!compact && <span className="helpline-desc">{r.description}</span>}
          {!r.verified && (
            <span className="helpline-unverified">Number not yet verified by the Lumen team</span>
          )}
        </li>
      ))}
    </ul>
  );
}

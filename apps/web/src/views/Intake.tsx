import {
  ArrowLeftIcon,
  CheckIcon,
  CopyIcon,
  CornerLeftUpIcon,
  FlameIcon,
  ListPlusIcon,
  MessageSquareIcon,
  SlidersHorizontalIcon,
  SparklesIcon,
  SplitIcon,
} from "lucide-react";
import { type ReactNode, useEffect, useMemo, useRef, useState } from "react";
import { Link, useOutletContext } from "react-router-dom";

import { api, ApiError } from "@/api";
import type { Shell } from "@/App";
import { EntityPicker } from "@/components/entity-picker";
import { PageHeader } from "@/components/page-header";
import { PriorityGlyph } from "@/components/priority";
import { StatusBadge } from "@/components/status-badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { Input } from "@/components/ui/input";
import { Spinner } from "@/components/ui/spinner";
import { Textarea } from "@/components/ui/textarea";
import { useToastManager } from "@/components/ui/toast";
import { ago } from "@/lib/format";
import {
  PRIORITY_LABEL,
  TASK_PRIORITIES,
  type TaskPriority,
  type TaskStatus,
} from "@/lib/types";

// --- wire shapes: apps/api/src/app/api/routers/intake.py ----------------------

type Candidate = {
  task_id: string;
  organisation_id: string;
  title: string;
  project_id: string | null;
  project_name: string | null;
  status: TaskStatus;
  closed: boolean;
  score: number;
  times_mentioned: number;
  last_mentioned_at: string | null;
};

type Proposal = {
  index: number;
  line: string;
  title: string;
  description: string | null;
  organisation_id: string | null;
  project_id: string | null;
  priority: TaskPriority;
  action_required_user_id: string | null;
  candidates: Candidate[];
  match_task_id: string | null;
  times_mentioned: number;
  nag: boolean;
  reason: string | null;
};

type OrgOption = {
  id: string;
  name: string;
  description: string | null;
  projects: { id: string; name: string }[];
  people: { id: string; name: string; email: string | null }[];
};

type ProposeOut = {
  items: Proposal[];
  organisations: OrgOption[];
  ai: boolean;
  ai_error: string | null;
  semantic: boolean;
};

type Outcome = {
  index: number;
  ok: boolean;
  action: Action;
  task_id: string | null;
  organisation_id: string | null;
  title: string | null;
  error: string | null;
};

type Action = "create" | "comment" | "mention";

/** One row as the person is editing it. */
type Row = {
  key: number;
  keep: boolean;
  action: Action;
  line: string;
  title: string;
  description: string;
  organisationId: string | null;
  projectId: string | null;
  priority: TaskPriority;
  actionRequiredId: string | null;
  candidates: Candidate[];
  matchId: string | null;
  comment: string;
  reason: string | null;
  showDetail: boolean;
  error: string | null;
};

/** From this many earlier mentions the row says so loudly — the server's
 *  `NAG_AFTER`; repeated here only to word a candidate picked by hand. */
const NAG_AFTER = 2;

const DRAFT_KEY = "intake-draft";

function readDraft(): string {
  try {
    return localStorage.getItem(DRAFT_KEY) ?? "";
  } catch {
    return "";
  }
}

function writeDraft(text: string) {
  try {
    if (text) localStorage.setItem(DRAFT_KEY, text);
    else localStorage.removeItem(DRAFT_KEY);
  } catch {
    // Private browsing: the draft just doesn't survive a reload.
  }
}

function defaultComment(line: string): string {
  const quoted = line
    .split("\n")
    .filter((l) => l.trim())
    .map((l) => `> ${l}`)
    .join("\n");
  return `This came up again:\n\n${quoted}`;
}

function toRow(p: Proposal): Row {
  return {
    key: p.index,
    keep: true,
    // A line that is already a task defaults to a comment on it — the
    // useful thing to do with "this again" is put it where the work is.
    action: p.match_task_id ? "comment" : "create",
    line: p.line,
    title: p.title,
    description: p.description ?? "",
    organisationId: p.organisation_id,
    projectId: p.project_id,
    priority: p.priority,
    actionRequiredId: p.action_required_user_id,
    candidates: p.candidates,
    matchId: p.match_task_id,
    comment: defaultComment(p.line),
    reason: p.reason,
    showDetail: false,
    error: null,
  };
}

function plural(n: number, one: string, many = `${one}s`) {
  return `${n} ${n === 1 ? one : many}`;
}

/**
 * Intake: paste a messy list, get it sorted into tasks.
 *
 * Three steps on one screen — write, review, done — and **nothing is
 * created until the review is saved**. The proposal is a guess (by a
 * language model when the installation has one, by similarity to existing
 * work when it doesn't), and a guess that has already filed twenty tasks is
 * one you tidy up by hand.
 *
 * **Every row starts kept.** The point is not clicking twenty times: you
 * untick what you don't want and fix what's wrong, the way Triage works
 * down a queue. A line that matches an existing task starts as a comment
 * on it instead of a new task, and says how many times you've raised it
 * before — from `NAG_AFTER` on, loudly.
 *
 * Cross-organisation like Sparks: rows can go to any organisation you're
 * in, and the rail's organisation is only the fallback for a line nothing
 * else places.
 */
export default function Intake() {
  const { currentOrg } = useOutletContext<Shell>();
  const toast = useToastManager();

  const [text, setText] = useState(readDraft);
  const [phase, setPhase] = useState<"write" | "sorting" | "review" | "saving" | "done">(
    "write",
  );
  const [result, setResult] = useState<ProposeOut | null>(null);
  const [rows, setRows] = useState<Row[]>([]);
  const [outcomes, setOutcomes] = useState<Outcome[]>([]);
  const [rulesOpen, setRulesOpen] = useState(false);
  // Keys for rows made by splitting one — past any index the server sends.
  const nextKey = useRef(1_000_000);

  useEffect(() => writeDraft(text), [text]);

  const orgs = useMemo(
    () => new Map((result?.organisations ?? []).map((o) => [o.id, o])),
    [result],
  );

  async function sort() {
    if (!text.trim()) return;
    setPhase("sorting");
    try {
      const out = await api<ProposeOut>("/intake/propose", {
        method: "POST",
        body: JSON.stringify({ text, organisation_id: currentOrg?.id ?? null }),
      });
      setResult(out);
      setRows(out.items.map(toRow));
      setPhase("review");
    } catch (err) {
      setPhase("write");
      toast.add({
        title: "Couldn't sort that",
        description: errorDetail(err) ?? "Try again in a moment.",
      });
    }
  }

  function patch(key: number, change: Partial<Row>) {
    setRows((current) => current.map((r) => (r.key === key ? { ...r, ...change } : r)));
  }

  /** Moving a row to another organisation drops what only made sense in the
   *  old one — a project and a person are both organisation-scoped. */
  function moveTo(row: Row, organisationId: string | null) {
    if (!organisationId || organisationId === row.organisationId) return;
    const org = orgs.get(organisationId);
    patch(row.key, {
      organisationId,
      projectId: org?.projects.some((p) => p.id === row.projectId) ? row.projectId : null,
      actionRequiredId: org?.people.some((p) => p.id === row.actionRequiredId)
        ? row.actionRequiredId
        : null,
    });
  }

  function chooseMatch(row: Row, candidate: Candidate | null) {
    if (!candidate) {
      patch(row.key, { matchId: null, action: "create" });
      return;
    }
    patch(row.key, {
      matchId: candidate.task_id,
      action: "comment",
      organisationId: candidate.organisation_id,
    });
  }

  /**
   * Where one task ends and the next begins is a guess, and the two ways it
   * goes wrong each get one click. **Merge** folds a row into the one above
   * — as description, or into the comment if that one is an existing task.
   */
  function mergeUp(key: number) {
    setRows((current) => {
      const i = current.findIndex((r) => r.key === key);
      if (i < 1) return current;
      const row = current[i];
      const prev = current[i - 1];
      const text = [row.title, row.description].filter((x) => x.trim()).join("\n");
      const merged: Row =
        prev.action === "create"
          ? {
              ...prev,
              description: [prev.description, text].filter((x) => x.trim()).join("\n"),
              line: `${prev.line}\n${row.line}`,
              showDetail: true,
            }
          : { ...prev, comment: `${prev.comment}\n> ${text.split("\n").join("\n> ")}` };
      return [...current.slice(0, i - 1), merged, ...current.slice(i + 1)];
    });
  }

  /** **Split** turns each line of a row's description into a task of its
   *  own, filed where the row was. */
  function split(key: number) {
    setRows((current) => {
      const i = current.findIndex((r) => r.key === key);
      if (i < 0) return current;
      const row = current[i];
      const parts = row.description
        .split("\n")
        .map((l) => l.replace(/^\s*(?:[-*•·]|\d{1,3}[.)]|\[[ xX]?\])\s+/, "").trim())
        .filter(Boolean);
      if (parts.length === 0) return current;
      const born = parts.map(
        (title): Row => ({
          ...row,
          key: nextKey.current++,
          title,
          description: "",
          line: title,
          candidates: [],
          matchId: null,
          reason: null,
          showDetail: false,
          error: null,
        }),
      );
      const head: Row = { ...row, description: "", showDetail: false };
      return [...current.slice(0, i), head, ...born, ...current.slice(i + 1)];
    });
  }

  const kept = rows.filter((r) => r.keep);
  const counts = {
    create: kept.filter((r) => r.action === "create").length,
    comment: kept.filter((r) => r.action === "comment").length,
    mention: kept.filter((r) => r.action === "mention").length,
  };
  const blocked = kept.filter((r) => r.action === "create" && (!r.title.trim() || !r.organisationId));

  async function save() {
    if (kept.length === 0 || blocked.length > 0) return;
    setPhase("saving");
    const body = kept.map((r) =>
      r.action === "create"
        ? {
            action: "create",
            organisation_id: r.organisationId,
            line: r.line,
            title: r.title.trim(),
            description: r.description.trim() || null,
            project_id: r.projectId,
            priority: r.priority,
            action_required_user_id: r.actionRequiredId,
          }
        : {
            action: r.action,
            organisation_id: r.candidates.find((c) => c.task_id === r.matchId)?.organisation_id,
            line: r.line,
            task_id: r.matchId,
            comment: r.action === "comment" ? r.comment : null,
          },
    );
    try {
      const out = await api<Outcome[]>("/intake/commit", {
        method: "POST",
        body: JSON.stringify({ rows: body }),
      });
      const failed = new Map<number, string>();
      out.forEach((o) => {
        if (!o.ok) failed.set(kept[o.index].key, o.error ?? "refused");
      });
      setOutcomes((previous) => [...previous, ...out.filter((o) => o.ok)]);
      if (failed.size === 0) {
        writeDraft("");
        setText("");
        setPhase("done");
        return;
      }
      // What worked is done and leaves the list; what didn't stays, with
      // the reason on it, for another go.
      setRows((current) =>
        current
          .filter((r) => !r.keep || failed.has(r.key))
          .map((r) => (failed.has(r.key) ? { ...r, error: failed.get(r.key) ?? null } : r)),
      );
      setPhase("review");
      toast.add({
        title: `${plural(failed.size, "row")} didn't save`,
        description: "They're still in the list, with the reason on each.",
      });
    } catch (err) {
      setPhase("review");
      toast.add({ title: "Couldn't save", description: errorDetail(err) ?? "Try again." });
    }
  }

  function startOver() {
    setRows([]);
    setResult(null);
    setOutcomes([]);
    setPhase("write");
  }

  return (
    <div className="flex flex-col gap-6">
      <PageHeader
        title="Intake"
        description="Paste your notes. One task per line, or separate tasks with a line (---) or a
          couple of empty lines and anything under a title becomes its description. It's sorted into
          your organisations and projects for you to check, and nothing is created until you save."
        actions={
          <div className="flex gap-2">
            <Button variant="outline" onClick={() => setRulesOpen(true)}>
              <SlidersHorizontalIcon />
              Rules
            </Button>
            {(phase === "review" || phase === "saving") && (
              <Button
                variant="outline"
                onClick={() => setPhase("write")}
                disabled={phase === "saving"}
              >
                <ArrowLeftIcon />
                Back to the text
              </Button>
            )}
          </div>
        }
      />
      <RulesDialog open={rulesOpen} onOpenChange={setRulesOpen} />

      {(phase === "write" || phase === "sorting") && (
        <div className="flex flex-col gap-3">
          <Textarea
            aria-label="Your list"
            value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
                e.preventDefault();
                void sort();
              }
            }}
            disabled={phase === "sorting"}
            placeholder={
              "Renew the passbolt certificate\n---\nLeadflow: celery workers stuck again\nThey stop picking up jobs after a deploy. Restart them and find out why.\n---\nAsk Anna for the Q1 invoices\n- both companies\n- before Friday"
            }
            className="min-h-72 font-mono text-sm"
            autoFocus
          />
          <div className="flex items-center justify-between gap-4">
            <span className="text-xs text-muted-foreground">
              {text.trim() ? "⌘↵ to sort" : "Saved as you type, in this browser only."}
            </span>
            <Button onClick={() => void sort()} disabled={!text.trim() || phase === "sorting"}>
              {phase === "sorting" ? <Spinner /> : <SparklesIcon />}
              {phase === "sorting" ? "Sorting…" : "Sort into tasks"}
            </Button>
          </div>
        </div>
      )}

      {(phase === "review" || phase === "saving") && result && (
        <>
          <HowItWasSorted result={result} />
          {rows.length === 0 ? (
            <p className="text-sm text-muted-foreground">Nothing left in the list.</p>
          ) : (
            <ul className="flex flex-col gap-3">
              {rows.map((row, i) => (
                <RowCard
                  key={row.key}
                  row={row}
                  onMergeUp={i > 0 ? () => mergeUp(row.key) : undefined}
                  onSplit={
                    row.action === "create" && row.description.trim()
                      ? () => split(row.key)
                      : undefined
                  }
                  orgs={result.organisations}
                  disabled={phase === "saving"}
                  onPatch={(change) => patch(row.key, change)}
                  onMove={(orgId) => moveTo(row, orgId)}
                  onMatch={(c) => chooseMatch(row, c)}
                />
              ))}
            </ul>
          )}
          <div className="sticky bottom-0 -mx-4 flex flex-wrap items-center justify-between gap-3 border-t bg-background/95 px-4 py-3 backdrop-blur">
            <span className="text-sm text-muted-foreground">
              {[
                counts.create && `${plural(counts.create, "new task")}`,
                counts.comment && `${plural(counts.comment, "comment")}`,
                counts.mention && `${plural(counts.mention, "reminder")} noted`,
              ]
                .filter(Boolean)
                .join(" · ") || "Nothing selected"}
              {blocked.length > 0 && ` — ${plural(blocked.length, "row")} needs a title`}
            </span>
            <Button
              onClick={() => void save()}
              disabled={kept.length === 0 || blocked.length > 0 || phase === "saving"}
            >
              {phase === "saving" ? <Spinner /> : <CheckIcon />}
              Save {kept.length > 0 ? kept.length : ""}
            </Button>
          </div>
        </>
      )}

      {phase === "done" && <Done outcomes={outcomes} onAgain={startOver} />}
    </div>
  );
}

function errorDetail(err: unknown): string | null {
  if (!(err instanceof ApiError)) return null;
  try {
    const detail = JSON.parse(err.body)?.detail;
    return typeof detail === "string" ? detail : null;
  } catch {
    return null;
  }
}

/** One line saying what did the sorting, so a rough guess reads as a rough
 *  guess — and a broken model configuration is visible to the person who
 *  can fix it, not only in the logs. */
function HowItWasSorted({ result }: { result: ProposeOut }) {
  const matched = result.items.filter((i) => i.match_task_id).length;
  let how: string;
  if (result.ai) how = "Sorted by AI, using your organisations' descriptions and similar tasks.";
  else if (result.ai_error)
    how = `Sorted by similarity to your existing tasks — the AI didn't answer (${result.ai_error}).`;
  else
    how = `Sorted by similarity to your existing tasks${result.semantic ? "" : ", by text only"}. No AI is set up on this installation.`;
  return (
    <p className="text-sm text-muted-foreground">
      {how}{" "}
      {matched > 0 &&
        `${plural(matched, "line")} look${matched === 1 ? "s" : ""} like ${matched === 1 ? "a task" : "tasks"} you already have.`}
    </p>
  );
}

function RowCard({
  row,
  orgs,
  disabled,
  onPatch,
  onMove,
  onMatch,
  onMergeUp,
  onSplit,
}: {
  row: Row;
  /** Absent on the first row — there's nothing above it. */
  onMergeUp?: () => void;
  /** Absent when there's no description to split. */
  onSplit?: () => void;
  orgs: OrgOption[];
  disabled: boolean;
  onPatch: (change: Partial<Row>) => void;
  onMove: (orgId: string | null) => void;
  onMatch: (candidate: Candidate | null) => void;
}) {
  const org = orgs.find((o) => o.id === row.organisationId) ?? null;
  const match = row.candidates.find((c) => c.task_id === row.matchId) ?? null;
  const others = row.candidates.filter((c) => c.task_id !== row.matchId && !c.closed);
  const matchOrg = match ? orgs.find((o) => o.id === match.organisation_id) : null;
  const creating = row.action === "create";

  return (
    <li
      className={`rounded-xl border bg-card p-3 transition-opacity ${row.keep ? "" : "opacity-50"}`}
    >
      <div className="flex items-start gap-3">
        <Checkbox
          checked={row.keep}
          onCheckedChange={(checked) => onPatch({ keep: checked === true })}
          aria-label={`Keep “${row.title}”`}
          className="mt-2"
          disabled={disabled}
        />
        <div className="flex min-w-0 flex-1 flex-col gap-2">
          {match && (
            <MatchNotice
              row={row}
              match={match}
              orgName={matchOrg?.name ?? ""}
              disabled={disabled || !row.keep}
              onPatch={onPatch}
              onUnmatch={() => onMatch(null)}
            />
          )}

          {creating && (
            <>
              <div className="flex flex-wrap items-center gap-2">
                <Input
                  value={row.title}
                  onChange={(e) => onPatch({ title: e.target.value })}
                  aria-label="Title"
                  className="min-w-64 flex-1 font-medium"
                  disabled={disabled || !row.keep}
                  maxLength={300}
                />
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => onPatch({ showDetail: !row.showDetail })}
                  disabled={!row.keep}
                >
                  {row.showDetail ? "Hide details" : row.description ? "Details" : "Add details"}
                </Button>
                {onSplit && (
                  <Button
                    variant="ghost"
                    size="icon-sm"
                    onClick={onSplit}
                    disabled={disabled || !row.keep}
                    aria-label={`Split “${row.title}” into separate tasks`}
                    title="Each line of the description becomes a task of its own"
                  >
                    <SplitIcon />
                  </Button>
                )}
                {onMergeUp && (
                  <Button
                    variant="ghost"
                    size="icon-sm"
                    onClick={onMergeUp}
                    disabled={disabled}
                    aria-label={`Merge “${row.title}” into the task above`}
                    title="Not a task of its own — make it part of the one above"
                  >
                    <CornerLeftUpIcon />
                  </Button>
                )}
              </div>
              {!row.showDetail && row.description.trim() && (
                // The description, visible without a click: whether the
                // lines were grouped right is the first thing to check.
                <button
                  type="button"
                  onClick={() => onPatch({ showDetail: true })}
                  className="line-clamp-3 text-left text-sm whitespace-pre-line text-muted-foreground hover:text-foreground"
                >
                  {row.description}
                </button>
              )}
              {row.showDetail && (
                <Textarea
                  value={row.description}
                  onChange={(e) => onPatch({ description: e.target.value })}
                  aria-label="Description"
                  placeholder="Description (markdown)"
                  className="min-h-16 text-sm"
                  disabled={disabled}
                />
              )}
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4">
                <EntityPicker
                  ariaLabel="Organisation"
                  items={orgs.map((o) => ({ value: o.id, label: o.name }))}
                  value={row.organisationId}
                  onChange={onMove}
                  disabled={disabled || !row.keep}
                />
                <EntityPicker
                  ariaLabel="Project"
                  items={(org?.projects ?? []).map((p) => ({ value: p.id, label: p.name }))}
                  value={row.projectId}
                  onChange={(v) => onPatch({ projectId: v })}
                  emptyLabel="No project"
                  placeholder="No project"
                  emptyMessage="No projects you can add tasks to here."
                  disabled={disabled || !row.keep}
                />
                <EntityPicker
                  ariaLabel="Priority"
                  items={TASK_PRIORITIES.map((p) => ({
                    value: p,
                    label: PRIORITY_LABEL[p],
                    icon: <PriorityGlyph priority={p} />,
                  }))}
                  value={row.priority}
                  onChange={(v) => v && onPatch({ priority: v as TaskPriority })}
                  disabled={disabled || !row.keep}
                />
                <EntityPicker
                  ariaLabel="Action required"
                  items={(org?.people ?? []).map((p) => ({
                    value: p.id,
                    label: p.name,
                    hint: p.email && p.email !== p.name ? p.email : undefined,
                  }))}
                  value={row.actionRequiredId}
                  onChange={(v) => onPatch({ actionRequiredId: v })}
                  emptyLabel="Nobody — triage"
                  placeholder="Nobody — triage"
                  searchPlaceholder="Find a person…"
                  disabled={disabled || !row.keep}
                />
              </div>
            </>
          )}

          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
            {row.line !== row.title && (
              <span className="max-w-full truncate font-mono" title={row.line}>
                “{row.line.split("\n")[0]}”
              </span>
            )}
            {row.reason && <span>{row.reason}</span>}
            {creating && others.length > 0 && (
              <span className="flex flex-wrap items-center gap-1">
                Might be:
                {others.map((c) => (
                  <button
                    key={c.task_id}
                    type="button"
                    className="rounded border px-1.5 py-0.5 hover:bg-muted disabled:opacity-50"
                    onClick={() => onMatch(c)}
                    disabled={disabled || !row.keep}
                    title={`Treat this line as “${c.title}”`}
                  >
                    {c.title}
                  </button>
                ))}
              </span>
            )}
          </div>
          {row.error && <p className="text-sm text-destructive">Not saved: {row.error}</p>}
        </div>
      </div>
    </li>
  );
}

/**
 * "You already have this one." The default is a comment on it, quoting the
 * line — a reminder to yourself, in the place the work is. "Just note it"
 * writes nothing anyone sees and only counts the mention; "Create anyway"
 * is for when the match is wrong.
 */
function MatchNotice({
  row,
  match,
  orgName,
  disabled,
  onPatch,
  onUnmatch,
}: {
  row: Row;
  match: Candidate;
  orgName: string;
  disabled: boolean;
  onPatch: (change: Partial<Row>) => void;
  onUnmatch: () => void;
}) {
  const times = match.times_mentioned;
  const nag = times >= NAG_AFTER;
  return (
    <div className="flex flex-col gap-2 rounded-lg border border-dashed p-2.5">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        {nag ? (
          <FlameIcon className="size-4 shrink-0" />
        ) : (
          <CopyIcon className="size-4 shrink-0 text-muted-foreground" />
        )}
        <span className="text-muted-foreground">
          {match.closed ? "You closed this one:" : "Already a task:"}
        </span>
        <Link
          to={`/orgs/${match.organisation_id}/tasks/${match.task_id}`}
          target="_blank"
          className="min-w-0 truncate font-medium hover:underline"
        >
          {match.title}
        </Link>
        <StatusBadge status={match.status} />
        <span className="text-xs text-muted-foreground">
          {orgName}
          {match.project_name ? ` · ${match.project_name}` : ""}
        </span>
      </div>
      {times > 0 && (
        <p className={nag ? "text-sm font-semibold" : "text-xs text-muted-foreground"}>
          {nag
            ? `You've brought this up ${times} times before — you really need to look at this one.`
            : `You've brought this up once before${match.last_mentioned_at ? `, ${ago(match.last_mentioned_at)}` : ""}.`}
        </p>
      )}
      <div className="flex flex-wrap gap-1.5">
        <ChoiceButton
          active={row.action === "comment"}
          onClick={() => onPatch({ action: "comment" })}
          disabled={disabled}
          icon={<MessageSquareIcon />}
        >
          Comment to remind me
        </ChoiceButton>
        <ChoiceButton
          active={row.action === "mention"}
          onClick={() => onPatch({ action: "mention" })}
          disabled={disabled}
          icon={<CheckIcon />}
        >
          Just note it
        </ChoiceButton>
        <ChoiceButton
          active={false}
          onClick={onUnmatch}
          disabled={disabled}
          icon={<ListPlusIcon />}
        >
          Not the same — create a task
        </ChoiceButton>
      </div>
      {row.action === "comment" && (
        <Textarea
          value={row.comment}
          onChange={(e) => onPatch({ comment: e.target.value })}
          aria-label="Comment"
          className="min-h-14 text-sm"
          disabled={disabled}
        />
      )}
    </div>
  );
}

function ChoiceButton({
  active,
  onClick,
  disabled,
  icon,
  children,
}: {
  active: boolean;
  onClick: () => void;
  disabled: boolean;
  icon: ReactNode;
  children: ReactNode;
}) {
  return (
    <Button
      variant={active ? "secondary" : "ghost"}
      size="sm"
      onClick={onClick}
      disabled={disabled}
      aria-pressed={active}
    >
      {icon}
      {children}
    </Button>
  );
}

function Done({ outcomes, onAgain }: { outcomes: Outcome[]; onAgain: () => void }) {
  const verb: Record<Action, string> = {
    create: "Created",
    comment: "Commented on",
    mention: "Noted",
  };
  return (
    <div className="flex flex-col gap-4">
      <ul className="flex flex-col divide-y rounded-xl border bg-card">
        {outcomes.map((o, i) => (
          <li key={i} className="flex items-center gap-3 px-3 py-2 text-sm">
            <span className="w-28 shrink-0 text-muted-foreground">{verb[o.action]}</span>
            {o.task_id && o.organisation_id ? (
              <Link
                to={`/orgs/${o.organisation_id}/tasks/${o.task_id}`}
                className="min-w-0 truncate font-medium hover:underline"
              >
                {o.title}
              </Link>
            ) : (
              <span className="truncate">{o.title}</span>
            )}
          </li>
        ))}
      </ul>
      <div>
        <Button variant="outline" onClick={onAgain}>
          <ListPlusIcon />
          Paste another list
        </Button>
      </div>
    </div>
  );
}

type Rules = {
  instructions: string;
  organisations: { id: string; name: string; ignored: boolean }[];
  ai_available: boolean;
};

/**
 * Your own rules for intake — `GET/PUT /intake/rules`. Two kinds, because
 * they work differently: **switching an organisation off** is exact (it is
 * left out before anything is searched or asked), while **the written
 * rules** are handed to the language model with every list and are only
 * as good as its reading of them — which is why the box says so when no
 * model is set up. Personal, like everything on this screen.
 */
function RulesDialog({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const toast = useToastManager();
  const [rules, setRules] = useState<Rules | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!open) return;
    setRules(null);
    api<Rules>("/intake/rules")
      .then(setRules)
      .catch(() => toast.add({ title: "Couldn't load your rules" }));
    // `toast` left out on purpose: refetching because a helper's identity
    // changed would wipe what's being typed. Opening is the only trigger.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  async function save() {
    if (!rules) return;
    setSaving(true);
    try {
      const saved = await api<Rules>("/intake/rules", {
        method: "PUT",
        body: JSON.stringify({
          instructions: rules.instructions,
          ignored_organisation_ids: rules.organisations.filter((o) => o.ignored).map((o) => o.id),
        }),
      });
      setRules(saved);
      onOpenChange(false);
      toast.add({ title: "Rules saved", description: "They apply from the next list you sort." });
    } catch (err) {
      toast.add({ title: "Couldn't save", description: errorDetail(err) ?? "Try again." });
    } finally {
      setSaving(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Intake rules</DialogTitle>
          <DialogDescription>
            Applied every time you sort a list. Only you see them.
          </DialogDescription>
        </DialogHeader>
        {rules === null ? (
          <Spinner />
        ) : (
          <div className="flex flex-col gap-5">
            <div className="flex flex-col gap-2">
              <Label>Organisations to sort into</Label>
              <ul className="flex flex-col gap-1.5">
                {rules.organisations.map((o) => (
                  <li key={o.id} className="flex items-center gap-2 text-sm">
                    <Checkbox
                      checked={!o.ignored}
                      onCheckedChange={(checked) =>
                        setRules({
                          ...rules,
                          organisations: rules.organisations.map((x) =>
                            x.id === o.id ? { ...x, ignored: checked !== true } : x,
                          ),
                        })
                      }
                      aria-label={`Sort into ${o.name}`}
                    />
                    <span className={o.ignored ? "text-muted-foreground line-through" : ""}>
                      {o.name}
                    </span>
                  </li>
                ))}
              </ul>
              <p className="text-xs text-muted-foreground">
                An organisation you untick is left out completely — nothing is filed there and
                nothing in it is matched.
              </p>
            </div>
            <div className="flex flex-col gap-2">
              <Label htmlFor="intake-instructions">Your rules, in your own words</Label>
              <Textarea
                id="intake-instructions"
                value={rules.instructions}
                onChange={(e) => setRules({ ...rules, instructions: e.target.value })}
                maxLength={4000}
                placeholder={
                  "Invoices, contracts and anything about payroll go to Finance.\nIgnore lines about the old shop — it's closed.\nWatch out for \"Acme\": that's a client in Agency, not the supplier.\nAnything mentioning a server is high priority."
                }
                className="min-h-36 text-sm"
              />
              <p className="text-xs text-muted-foreground">
                {rules.ai_available
                  ? "Given to the AI with every list you sort, alongside each organisation's own description."
                  : "No AI is set up on this installation, so these are kept but not used yet — switching organisations off above works either way."}
              </p>
            </div>
          </div>
        )}
        <DialogFooter>
          <DialogClose render={<Button variant="ghost" />}>Cancel</DialogClose>
          <Button onClick={() => void save()} disabled={!rules || saving}>
            {saving && <Spinner />}
            Save rules
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

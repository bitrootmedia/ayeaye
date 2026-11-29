import {
  BellIcon,
  BookOpenIcon,
  BookmarkIcon,
  BotIcon,
  CalendarDaysIcon,
  CalendarIcon,
  CircleDotIcon,
  ClockIcon,
  CommandIcon,
  CompassIcon,
  FolderKanbanIcon,
  InboxIcon,
  KeyRoundIcon,
  ListPlusIcon,
  MessagesSquareIcon,
  NotebookIcon,
  PackageIcon,
  ScrollTextIcon,
  SearchIcon,
  SendIcon,
  ServerCogIcon,
  ShieldCheckIcon,
  UsersIcon,
  type LucideIcon,
} from "lucide-react";
import { Link } from "react-router-dom";

import { PageHeader } from "@/components/page-header";
import { BRAND } from "@/lib/brand";

type Section = { id: string; title: string; icon: LucideIcon };

// The same icon the rail uses for the equivalent nav item, where there is
// one — a section about Tasks carries the identical glyph the Tasks link
// in the sidebar does, so the two visibly correspond.
const SECTIONS: Section[] = [
  { id: "overview", title: "Overview", icon: CompassIcon },
  { id: "organisations", title: "Organisations & people", icon: UsersIcon },
  { id: "projects", title: "Projects & sharing", icon: FolderKanbanIcon },
  { id: "tasks", title: "Tasks", icon: CircleDotIcon },
  { id: "triage", title: "Triage", icon: InboxIcon },
  { id: "intake", title: "Intake: pasting a list", icon: ListPlusIcon },
  { id: "chats", title: "Chats", icon: MessagesSquareIcon },
  { id: "search", title: "Search", icon: SearchIcon },
  { id: "time", title: "Time tracking", icon: ClockIcon },
  { id: "planner", title: "Planner", icon: CalendarDaysIcon },
  { id: "calendar", title: "Calendar & reminders", icon: CalendarIcon },
  { id: "notepad", title: "Notepad", icon: NotebookIcon },
  { id: "knowledge-base", title: "Knowledge base & recall", icon: BookOpenIcon },
  { id: "bookmarks", title: "Bookmarks", icon: BookmarkIcon },
  { id: "changelog", title: "Changelog", icon: ScrollTextIcon },
  { id: "notifications", title: "Notifications", icon: BellIcon },
  { id: "telegram", title: "Telegram", icon: SendIcon },
  { id: "security", title: "Two-factor authentication", icon: ShieldCheckIcon },
  { id: "export", title: "Taking your data out", icon: PackageIcon },
  { id: "api", title: "Your own assistant, and the API", icon: KeyRoundIcon },
  { id: "agent-queue", title: "Handing work to an assistant", icon: BotIcon },
  { id: "shortcuts", title: "Keyboard shortcuts", icon: CommandIcon },
  { id: "admin", title: "Running this installation", icon: ServerCogIcon },
];

const ICON_FOR: Record<string, LucideIcon> = Object.fromEntries(
  SECTIONS.map((s) => [s.id, s.icon]),
);

/**
 * The user manual. Not a marketing page — Landing.tsx already covers "what
 * is this" for someone who hasn't signed up. This is for someone who has,
 * and wants to know what's possible without hunting for it screen by
 * screen. Reachable from the bottom of the rail, deliberately unobtrusive:
 * it sits beside the theme toggle and Log out, not in the main navigation
 * a first-time visitor's eye lands on.
 */
export default function Help() {
  return (
    <>
      <PageHeader
        crumbs={[{ label: "Help" }]}
        title="Help"
        description={`What ${BRAND.name} does, and how to get at it.`}
      />

      <div className="grid gap-8 lg:grid-cols-[14rem_1fr]">
        <nav className="hidden lg:block">
          <ul className="sticky top-4 space-y-1 text-sm">
            {SECTIONS.map((s) => (
              <li key={s.id}>
                <a
                  href={`#${s.id}`}
                  className="block rounded-md px-2 py-1 text-muted-foreground hover:bg-accent/50 hover:text-foreground"
                >
                  {s.title}
                </a>
              </li>
            ))}
          </ul>
        </nav>

        <div className="max-w-3xl space-y-10 text-sm leading-relaxed">
          <Section id="overview" title="Overview">
            <p>
              {BRAND.name} is organisations, projects and tasks — or just tasks with no
              project, for the kind of thing that doesn&rsquo;t belong to one. Everything is
              private until someone shares it: a new organisation, project or task starts
              visible only to whoever created it.
            </p>
            <p>
              Switch organisations from the icon at the top of the rail. Most of the rail
              changes with it — Tasks, Projects, Planner and the rest all belong to whichever
              organisation is current. Your inbox, reminders and account settings don&rsquo;t;
              they sit below a divider because they follow you, not the organisation.
            </p>
          </Section>

          <Section id="organisations" title="Organisations & people">
            <p>
              Create one from the switcher. You own it, and can invite people from{" "}
              <strong>People</strong> in the rail — by email, if the installation sends mail,
              or with a copyable link that works either way. The link is the one that always
              works: paste it into any chat and whoever opens it joins by clicking, no email
              required.
            </p>
            <p>
              Three roles: <strong>member</strong> sees only what&rsquo;s shared with them,{" "}
              <strong>admin</strong> can see and administer everything in the organisation, and{" "}
              <strong>owner</strong> can additionally rename or delete it and hand out the
              owner role itself. An admin is the escape hatch when something needs sorting out
              — a project whose only member left, say.
            </p>
            <p>
              The organisation&rsquo;s dashboard leads with two things worth knowing about:{" "}
              <strong>announcements</strong> (posted by an admin, everyone sees them) and{" "}
              <strong>out of office</strong> (set your own from Account, and it shows on
              everyone&rsquo;s dashboard a fortnight ahead — the point is a colleague checks
              before asking you for something).
            </p>
          </Section>

          <Section id="projects" title="Projects & sharing">
            <p>
              A project is private to whoever creates it, full stop — not even an
              organisation admin can see it until it&rsquo;s shared, or until they need the
              admin escape hatch above. Share it with a specific person or a whole team, at{" "}
              <strong>Read</strong> or <strong>Write</strong>, from the project&rsquo;s own
              page. A single task can also be shared on its own, without sharing the whole
              project it&rsquo;s filed in — do that from the task screen&rsquo;s own sharing
              card.
            </p>
            <p>
              <strong>Project groups</strong> are labels for tidiness, nothing more — filing a
              project in one doesn&rsquo;t grant anybody access to it. Archive a project you&rsquo;re
              done with rather than deleting it if you might want the history later; both,
              along with handing over ownership, live on the project&rsquo;s own page.
            </p>
          </Section>

          <Section id="tasks" title="Tasks">
            <p>
              Every task has a <strong>status</strong> (To do, In progress, Review, On hold,
              Blocker) and, separately, whether it&rsquo;s <strong>closed</strong> — a task can
              close from any status, because closing and finishing aren&rsquo;t always the
              same thing. <strong>Priority</strong> is a separate six-level scale shown as a
              small chevron, Normal by default.
            </p>
            <p>
              View the list as a <strong>board</strong> (grouped by status or priority) or a{" "}
              <strong>list</strong> (sortable, filterable, one row per task) — toggle in the
              top right of Tasks. A view you&rsquo;ve filtered or sorted lives in the address
              bar, so you can send the exact link to a colleague.
            </p>
            <p>
              The <strong>owner</strong> is the only person who can close a task (an
              organisation admin can too). <strong>Action required</strong> is different: at
              most one person, who gets a nudge the moment you set it, and the owner hears
              back the moment they clear it. Due date, and separately an estimated start date
              and estimated hours, are there for planning and don&rsquo;t drive anything else
              automatically.
            </p>
            <p>
              <strong>Depends on</strong> links one task to another it&rsquo;s waiting on — purely
              informational, so closing a task with an open dependency still works; it&rsquo;s
              there so you can see at a glance what&rsquo;s actually blocking you.{" "}
              <strong>Tags</strong> are shared vocabulary across the organisation, and one
              particular tag property — taking a task <em>off the board</em> — is how you keep
              a reference item (a runbook, a checklist that isn&rsquo;t really "to do") out of
              the way without deleting it; it stays fully searchable.
            </p>
            <p>
              A task also carries <strong>checklists</strong> (more than one, if you like),{" "}
              <strong>sheets</strong> (a grid — rows and columns you name yourself, and each
              column holds either a checkbox or text, for "run the same three checks across
              twenty servers" beside each server's version or provider; resetting a sheet
              unticks the boxes and keeps the text),{" "}
              <strong>files</strong> (drag and drop, or paste a screenshot straight into the
              description) and a <strong>comment thread</strong> with realtime updates and
              voice notes. A <strong>private note</strong> on a task is yours alone — nobody
              else, including an admin, can ever read it. <strong>Pin</strong> a task to have
              it follow you to your dashboard.
            </p>
            <p>
              <strong>Hiding</strong> a task is the one place access gets taken away rather
              than given: only the actual owner can do it, and while hidden, nobody else can
              see it — not even an organisation admin. Un-hiding restores exactly who could
              see it before.
            </p>
          </Section>

          <Section id="triage" title="Triage">
            <p>
              <strong>Triage</strong> lists every open task you can see that has{" "}
              <em>nobody</em> set as action-required — the work that hasn&rsquo;t been picked
              up. Most screens answer &ldquo;what&rsquo;s mine&rdquo; or &ldquo;what&rsquo;s
              everything&rdquo;; this one answers the question in between.
            </p>
            <p>
              Each row lets you do the two things triage is: set <strong>how urgent</strong>{" "}
              it is, and pick <strong>who should act</strong>. Naming somebody takes the task
              out of the queue, because it now has somebody on it — they&rsquo;re notified
              exactly as they would be if you&rsquo;d set it from the task itself. Changing a
              priority leaves the task right where it is; it still needs a person.
            </p>
            <p>
              If you only have read access to a task, you&rsquo;ll see it here but won&rsquo;t
              be offered either control.
            </p>
            <p>
              An empty Triage screen is good news, not a broken one — it means nothing you
              can see is waiting for someone to claim it.
            </p>
          </Section>

          <Section id="intake" title="Intake: pasting a list">
            <p>
              <Link to="/intake" className="underline underline-offset-2">
                <strong>Intake</strong>
              </Link>{" "}
              (in the rail, near Sparks) turns a loose list into tasks. Paste whatever you have —
              notes from a meeting, a week&rsquo;s worth of things to do. A short list becomes
              one task per line. To give a task a description, put it under the title and
              separate tasks with a line of dashes (<code className="rounded bg-muted px-1 py-0.5 font-mono text-xs">---</code>)
              or a couple of empty lines; an indented line, or a sentence under a title, is
              read as description too. The grouping is a best guess — on the review screen
              each row can be <em>merged into the task above</em> or <em>split</em> into
              separate tasks with one click.
            </p>
            <p>
              <strong>Sort into tasks</strong> proposes, for every line, which organisation and
              project it belongs to, how urgent it is, and — when the line says so (&ldquo;ask
              Anna…&rdquo;) — who it&rsquo;s waiting on. It works across every organisation
              you&rsquo;re in, and only ever offers projects you&rsquo;re allowed to add tasks
              to. <strong>Nothing is created yet</strong>: every row arrives ticked, you untick
              what you don&rsquo;t want, fix what&rsquo;s wrong, and press <strong>Save</strong>{" "}
              once.
            </p>
            <p>
              <strong>A line you already have a task for</strong> is shown as that task instead,
              and by default saving adds a comment to it quoting your line — a reminder to
              yourself, where the work is. You can choose <em>Just note it</em> instead, or{" "}
              <em>Not the same</em> if the match is wrong. Intake remembers each time a line
              pointed at a task, and once you&rsquo;ve raised the same one a few times it tells
              you so, plainly. Only you see that count.
            </p>
            <p>
              Placing lines well depends on knowing what each organisation does. Admins can
              describe it under the organisation&rsquo;s <strong>Settings</strong> &mdash;
              &ldquo;client work for Acme: landing pages, ads, tracking&rdquo; is exactly the
              kind of hint that helps. If this installation has an AI model set up, it reads
              those descriptions; if not, Intake places each line next to the most similar work
              you already have, and says which it did.
            </p>
            <p>
              <strong>Rules</strong>, at the top of the Intake screen, are yours alone and apply
              every time you sort. Untick an organisation to leave it out completely — nothing
              is filed there and nothing in it is matched. And write your own rules in plain
              words (&ldquo;invoices go to Finance&rdquo;, &ldquo;ignore anything about the old
              shop&rdquo;, &ldquo;Acme is a client, not the supplier&rdquo;): the AI reads them
              with every list, alongside each organisation&rsquo;s description.
            </p>
            <p>
              Your own assistant can do the same over the API (see{" "}
              <a href="#api" className="underline underline-offset-2">
                Your own assistant
              </a>
              ): it proposes first, and only saves what you&rsquo;ve agreed to.
            </p>
          </Section>

          <Section id="chats" title="Chats">
            <p>
              <strong>Chats</strong> is one list of every conversation you&rsquo;re in:
              direct messages, groups, and the comment threads on tasks and projects you
              have a stake in — ones you own, are asked to act on, were named in, wrote in
              or read. Newest first, pinned ones on top, and searching looks through what
              was said as well as who said it.
            </p>
            <p>
              Start one with <strong>New message</strong>, or <strong>Message</strong> on
              somebody&rsquo;s profile; a message to yourself is your Saved messages.
              <strong> Open in Chats</strong> on a task opens its comments here — a reply
              from Chats is a comment on the task, and the other way round.
            </p>
            <p>
              <strong>Direct messages and groups are private to the people in them.</strong>{" "}
              Unlike everything else in an organisation, an admin can&rsquo;t open them,
              search them or remove what you wrote. Messages stay until whoever wrote them
              deletes them.
            </p>
            <p>
              Mute a chat to stop its notifications (being @mentioned still reaches you);
              archive it to tidy it away until something new arrives. A green dot means
              that person has {BRAND.name} open right now.
            </p>
          </Section>

          <Section id="search" title="Search">
            <p>
              Press <kbd className="rounded border px-1 font-mono text-xs">⌘K</kbd> (or{" "}
              <kbd className="rounded border px-1 font-mono text-xs">Ctrl K</kbd>) from
              anywhere to search tasks, projects and your own notes across the current
              organisation. It&rsquo;s typo-tolerant, and it only ever shows you things you
              could already open — search doesn&rsquo;t leak what sharing already hides.
            </p>
          </Section>

          <Section id="time" title="Time tracking">
            <p>
              One running timer at a time, across every organisation — starting a new one
              stops whatever was already running, and the header shows a live clock wherever
              you are. Prefer to log after the fact? Type it the way you&rsquo;d say it out
              loud — "1h30", "45", "1.5h" all work. Rollups by person, project or task are on
              the Time screen.
            </p>
            <p>
              Organisation <strong>owners and admins</strong> also get{" "}
              <strong>Work reports</strong> in the rail: who worked on what and when over any
              date range, hours per day, which hours of the week the work happens in, and who
              is on what right now — their running timer and their tasks in progress. Filter
              by person or project; the filters stay in the address bar, so a report can be
              sent as a link. Hours on a task somebody has hidden aren&rsquo;t counted, the
              same as everywhere else.
            </p>
            <p>
              They also get a <strong>weekly report</strong> by email every Monday morning,
              one per organisation they run: hours by person, tasks opened and closed, and
              articles and facts added the week before, with a link to that week&rsquo;s work
              report. A quiet week sends nothing. It goes out at the same hour as your daily
              summary; turn it off on the{" "}
              <Link to="/account" className="underline underline-offset-2">
                Account
              </Link>{" "}
              screen.
            </p>
          </Section>

          <Section id="planner" title="Planner">
            <p>
              Your own board over the tasks you can see: a pool of unplanned work on one side,
              and five buckets — Today, Tomorrow, This week, Next week, Someday — on the
              other. Drag a task into a bucket, or do it by keyboard. It&rsquo;s personal:
              putting a task in your Today doesn&rsquo;t move it for anyone else.
            </p>
            <p>
              An organisation <strong>admin</strong> can pick another member at the top of
              this screen and arrange <em>their</em> board — which is how you queue a day&rsquo;s
              work for somebody, in the order you want it done. It never widens what they can
              see: a task they don&rsquo;t have access to can&rsquo;t be put on their board,
              and one they lose access to drops off it. That same override is how you hand a
              list of work to an assistant — see{" "}
              <a href="#agent-queue" className="underline underline-offset-2">
                Handing work to an assistant
              </a>
              .
            </p>
          </Section>

          <Section id="calendar" title="Calendar & reminders">
            <p>
              The <strong>calendar</strong> shows every visible task&rsquo;s due date (shared,
              like the task list itself), your own reminders (private), and everyone&rsquo;s
              out-of-office, on one month grid. A <strong>reminder</strong> can hang off a
              task or stand alone, and warns you once the day before and once on the day —
              moving it clears both warnings, so it doesn&rsquo;t go quiet forever after a
              snooze.
            </p>
          </Section>

          <Section id="notepad" title="Notepad">
            <p>
              Free-form personal notes, scoped to an organisation and autosaved as you type —
              for the kind of thing that isn&rsquo;t about any one task. Only you ever see
              your own notes here.
            </p>
          </Section>

          <Section id="knowledge-base" title="Knowledge base &amp; recall">
            <p>
              Books hold what&rsquo;s worth writing down once and finding again. A book is
              private to whoever made it until they share it, exactly like a project, and
              holds two kinds of thing.
            </p>
            <p>
              <strong>Articles</strong> are documents &mdash; a runbook, a policy, a how-to.
              Each starts as your own private draft and every edit is kept in its history;
              publish it when it&rsquo;s ready for everyone the book is shared with.
            </p>
            <p>
              <strong>Facts</strong> are a few sentences worth knowing next time: a gotcha
              that cost an afternoon, a decision and the reason for it, what an incident
              turned out to be. There&rsquo;s no draft step &mdash; a fact is readable by
              the book&rsquo;s readers the moment it&rsquo;s added. When one stops being
              true, mark it <em>No longer true</em> rather than deleting it: it drops out of
              recall but stays in the book&rsquo;s history. Facts your assistant writes say
              &ldquo;via&rdquo; and the name of the token it used.
            </p>
            <p>
              <strong>Recall</strong>, the box at the top of the knowledge base, is the
              question &ldquo;what do we already know about this?&rdquo;. It searches facts,
              articles and tasks &mdash; closed ones too, since last spring&rsquo;s incident
              is exactly what you&rsquo;re after &mdash; and, where your installation has it
              turned on, by meaning as well as by words, so &ldquo;how do we rotate the
              certificates&rdquo; finds the note that says &ldquo;renewing TLS&rdquo;. It only
              ever shows what you could open yourself. Tags work across all three, so the
              runbook and the task can be found under the same word.
            </p>
          </Section>

          <Section id="bookmarks" title="Bookmarks">
            <p>
              Links the whole organisation shares — the staging site, the shared drive, a
              supplier&rsquo;s portal. Unlike the notepad above, everyone in the
              organisation sees the same list: anyone can add a link, give it a short
              description, and drag the list into whatever order makes sense.
            </p>
            <p>
              A link can be edited or removed by whoever added it, or by an organisation
              admin. <strong>Pinning is the organisation&rsquo;s owner alone</strong> — a
              pinned link sits at the top of the list for everybody, so it&rsquo;s the one
              thing here an admin can&rsquo;t do. If you don&rsquo;t see a pin button, that
              isn&rsquo;t a fault: you&rsquo;ll still see which links are pinned, under
              their own heading.
            </p>
          </Section>

          <Section id="changelog" title="Changelog">
            <p>
              A dated record of what happened, kept by the whole organisation &mdash; a
              version lift, a config change, a supplier switched. Each entry is a date, a
              short description, and whoever wrote it down, newest first.
            </p>
            <p>
              <strong>The date is the date it happened</strong>, not the date you typed it
              in, so Tuesday&rsquo;s change can be recorded on Thursday and still land in
              the right place. Anyone in the organisation can add an entry; correcting or
              removing one is whoever recorded it, or an organisation admin. A corrected
              entry is marked as edited, so the log never quietly rewrites itself.
            </p>
            <p>
              Entries turn up in search (&#8984;K) alongside tasks and projects, and
              opening one lands you on the log already narrowed to what you searched for.
              There&rsquo;s a filter box on the screen itself too, and what it&rsquo;s
              showing stays in the address bar &mdash; so a narrowed log is something you
              can send a colleague.
            </p>
          </Section>

          <Section id="notifications" title="Notifications">
            <p>
              One inbox, in the rail, across every organisation you&rsquo;re in. Open a
              notification to jump to what changed and mark it read at once, or use the
              per-row buttons to mark read or delete without leaving the list — "Mark all
              read" clears everything in one go.
            </p>
            <p>
              Where a nudge <em>also</em> reaches you is configured from{" "}
              <Link to="/account" className="underline underline-offset-2">
                Account → Notification channels
              </Link>
              : email always exists, and you can add Telegram or a generic webhook, then
              choose which kinds of notification go to which channel in the table underneath.
            </p>
          </Section>

          <Section id="telegram" title="Telegram">
            <p>
              Link a chat from Account → Notification channels — it opens a deep link, tap
              Start in Telegram and you&rsquo;re linked. Once linked, the bot understands:
            </p>
            <ul className="list-disc space-y-1 pl-5">
              <li>
                <code className="rounded bg-muted px-1 py-0.5 font-mono text-xs">
                  /task &lt;title&gt;
                </code>{" "}
                — create a task. A second line onward becomes its description.
              </li>
              <li>
                <code className="rounded bg-muted px-1 py-0.5 font-mono text-xs">
                  /org &lt;name&gt;
                </code>{" "}
                — if you&rsquo;re in more than one organisation, choose which one{" "}
                <code className="rounded bg-muted px-1 py-0.5 font-mono text-xs">/task</code>{" "}
                files into. Belong to exactly one? It&rsquo;s picked automatically.
              </li>
              <li>
                <code className="rounded bg-muted px-1 py-0.5 font-mono text-xs">/help</code> —
                a reminder of all of this, from inside the chat itself.
              </li>
            </ul>
            <p>
              A plain message, with no command, creates nothing — it has to be an explicit{" "}
              <code className="rounded bg-muted px-1 py-0.5 font-mono text-xs">/task</code>, on
              purpose, so a stray reply in the chat never accidentally becomes a task.
            </p>
          </Section>

          <Section id="security" title="Two-factor authentication">
            <p>
              Turn it on yourself from Account, any time — scan the QR code with an
              authenticator app and keep the ten backup codes it gives you somewhere safe. An
              organisation can also require it for everyone; if you haven&rsquo;t already set
              it up when that happens, you&rsquo;re asked to at your next sign-in, not mid-session.
              Lost your device? An organisation admin can reset your two-factor setup from the
              People roster.
            </p>
          </Section>

          <Section id="export" title="Taking your data out">
            <p>
              Build a ZIP of everything you can see — one folder per task, its files inside —
              from an organisation&rsquo;s own <strong>Settings</strong> screen (in the rail,
              near the bottom) for everything, or from a single project&rsquo;s own page to
              scope it to just that project. It builds in the background; come back and
              download it once it says Ready. Nobody else, not even an admin, can see or
              download <em>your</em> export — it only ever reflects your own access.
            </p>
          </Section>

          <Section id="api" title="Your own assistant, and the API">
            <p>
              Connect an AI assistant (Claude Code, or anything else that speaks MCP) to your
              own account from{" "}
              <Link to="/account" className="underline underline-offset-2">
                Account → Access tokens
              </Link>
              . Make a token — read-only to start, or read/write if you want it to create
              tasks and comment as you — and copy the command shown right after, which
              connects it in one step. A token only ever reaches what <em>you</em> can reach.
            </p>
            <p>
              A connected assistant shares the team&rsquo;s memory through the{" "}
              <a href="#knowledge-base" className="underline underline-offset-2">
                knowledge base
              </a>
              : it can <em>recall</em> what the team knows before starting on something, and{" "}
              <em>remember</em> a fact when it learns something the next session should know.
              Give it a book to write into and share that book with whoever should read it.
            </p>
            <p>
              Prefer to script against the REST API directly? It&rsquo;s fully documented,
              with a try-it-yourself explorer, at{" "}
              <code className="rounded bg-muted px-1 py-0.5 font-mono text-xs">/api/docs</code>{" "}
              on this same address — no separate host or port to find.
            </p>
          </Section>

          <Section id="agent-queue" title="Handing work to an assistant">
            <p>
              An assistant can work through a list of tasks on its own, in an order you set,
              commenting on each as it goes — rather than being told what to do one
              conversation at a time. There&rsquo;s no separate queue to set up:{" "}
              <strong>an assistant&rsquo;s planner is its queue</strong>, and you fill it the
              same way you&rsquo;d arrange anyone&rsquo;s.
            </p>
            <p>
              <strong>Give the assistant its own account.</strong> Sign it up like a person
              (a{" "}
              <code className="rounded bg-muted px-1 py-0.5 font-mono text-xs">
                you+claude@…
              </code>{" "}
              address is fine), invite it from <strong>People</strong>, and open the invite
              link while signed in as it. Then, still as it, make a <strong>read/write</strong>{" "}
              token under Account → Access tokens and give that to the assistant. Its own
              account is what makes its comments say who wrote them, keeps its plate separate
              from yours, and lets you take its access away in one click without touching
              your own.
            </p>
            <p>
              <strong>Queue the work.</strong> Create the tasks, then go to{" "}
              <strong>Planner</strong>, choose the assistant at the top of the screen, and drag
              the tasks into its buckets — Today first, in the order you want them done.
              Position is the order; nothing else is. Setting{" "}
              <strong>Action required</strong> to the assistant on each task is worth doing
              too: it&rsquo;s what lets the assistant open a task you haven&rsquo;t shared any
              other way, and it&rsquo;s what tells you the work is back when it clears.
            </p>
            <p>
              <strong>What it does with them.</strong> It asks for the top of its board, works
              the task, writes what it found in the comments, takes it off its own board and
              hands it back to you — usually by moving the status to <strong>Review</strong>{" "}
              and putting Action required back on you, which lands in your inbox. It
              won&rsquo;t close anything: closing is the owner&rsquo;s call, and an assistant
              that thinks something is finished is expected to say so in a comment and let you
              press the button.
            </p>
            <p>
              You can queue for <strong>more than one</strong> assistant — each gets its own
              account, its own token and its own board, and they never see each other&rsquo;s.
              What isn&rsquo;t defended against is two sessions sharing <em>one</em> account
              and board: nothing stops them both starting the same task, so give each one its
              own account.
            </p>
            <p className="text-muted-foreground">
              An assistant reads its queue with the{" "}
              <code className="rounded bg-muted px-1 py-0.5 font-mono text-xs">next_task</code>{" "}
              and{" "}
              <code className="rounded bg-muted px-1 py-0.5 font-mono text-xs">my_planner</code>{" "}
              tools, and clears finished work with{" "}
              <code className="rounded bg-muted px-1 py-0.5 font-mono text-xs">unplan_task</code>.
              Nothing needs configuring for those — connecting the token is the whole setup.
            </p>
          </Section>

          <Section id="shortcuts" title="Keyboard shortcuts">
            <ul className="list-disc space-y-1 pl-5">
              <li>
                <kbd className="rounded border px-1 font-mono text-xs">⌘K</kbd> /{" "}
                <kbd className="rounded border px-1 font-mono text-xs">Ctrl K</kbd> — search,
                from anywhere
              </li>
              <li>
                <kbd className="rounded border px-1 font-mono text-xs">Esc</kbd> — close
                whatever&rsquo;s open on top: a dialog, a picker, search itself
              </li>
              <li>Arrow keys move through a picker&rsquo;s or search&rsquo;s results; Enter chooses one</li>
            </ul>
          </Section>

          <Section id="admin" title="Running this installation">
            <p className="text-muted-foreground">
              Only relevant if you&rsquo;re the one who set this installation up — everyone
              else can skip this section.
            </p>
            <p>
              There&rsquo;s an <strong>Instance</strong> item at the bottom of the rail for
              whoever runs this installation: who&rsquo;s signed up, what organisations exist,
              how recently each was active, and the ability to suspend an account or a whole
              organisation. It doesn&rsquo;t appear for anybody else.
            </p>
            <p>
              <strong>The front page is yours.</strong> Under <strong>Front door</strong> in
              that panel, the heading people see at{" "}
              <code className="rounded bg-muted px-1 py-0.5 font-mono text-xs">/</code> is
              whatever you type &mdash; leave it empty and it&rsquo;s the product&rsquo;s own
              name. The same card closes registration: the Create account buttons disappear
              from the front page and the server turns away a sign-up from an address nobody
              has invited. People you invite by email can still create their account and join,
              so closing the door doesn&rsquo;t shut out the people you let in.
            </p>
            <p>
              <strong>Being handed that panel is done from a shell, never from the panel
              itself.</strong> That&rsquo;s deliberate: a screen that could appoint its own
              successors would turn one stolen session into a permanent one. The same
              commands do everything the panel does, for when it&rsquo;s easier to reach a
              terminal than a browser:
            </p>
            <pre className="overflow-x-auto rounded-lg border bg-muted/40 p-3 font-mono text-xs">
              {`./scripts/instance.sh grant-admin someone@example.com   # hand over the panel
./scripts/instance.sh revoke-admin someone@example.com
./scripts/instance.sh admins     # who has it

./scripts/instance.sh stats      # totals for the whole installation
./scripts/instance.sh users      # accounts, newest first
./scripts/instance.sh orgs       # organisations, with member and task counts
./scripts/instance.sh suspend someone@example.com --reason "why"
./scripts/instance.sh restore someone@example.com
./scripts/instance.sh suspend-org their-slug --reason "why"
./scripts/instance.sh restore-org their-slug

./scripts/instance.sh headline "Ops, at Acme"   # or no argument, to clear it
./scripts/instance.sh close-signups             # and open-signups`}
            </pre>
            <p>
              Suspending an account blocks sign-in and ends any session already open.
              Suspending an organisation locks everybody in it out of that one organisation
              and tells them why, leaving the rest of their account alone. Neither touches
              any data, and <strong>restore</strong> puts things straight back.
            </p>
            <p>
              <strong>Running the installation is not a way to read people&rsquo;s work.</strong>{" "}
              The panel and the commands show counts, dates and names only — never anyone&rsquo;s
              tasks, comments, notes or files — and holding the panel gives no extra access
              inside any organisation at all. A hidden task stays hidden, a private note stays
              private, and an organisation you&rsquo;re not a member of is as invisible to you
              as it is to anybody else.
            </p>
            <p>
              Email and Telegram are both optional infrastructure: leave them unconfigured and
              the product still works, with an honest message instead of a dead link wherever
              they&rsquo;d otherwise be used. To turn Telegram on:
            </p>
            <ol className="list-decimal space-y-2 pl-5">
              <li>
                Message{" "}
                <a
                  href="https://t.me/BotFather"
                  target="_blank"
                  rel="noreferrer"
                  className="underline underline-offset-2"
                >
                  @BotFather
                </a>{" "}
                on Telegram, <code className="rounded bg-muted px-1 py-0.5 font-mono text-xs">
                  /newbot
                </code>
                . It gives you a token.
              </li>
              <li>
                Set both variables in the server&rsquo;s <code className="rounded bg-muted px-1 py-0.5 font-mono text-xs">.env</code>:
                <pre className="mt-1 overflow-x-auto rounded-lg bg-muted p-3 font-mono text-xs">
{`TELEGRAM_BOT_TOKEN=<the token BotFather gave you>
TELEGRAM_BOT_USERNAME=<the bot's username, no leading @>`}
                </pre>
              </li>
              <li>
                Restart the stack so <code className="rounded bg-muted px-1 py-0.5 font-mono text-xs">api</code> and{" "}
                <code className="rounded bg-muted px-1 py-0.5 font-mono text-xs">worker</code> actually
                pick up the new variables — editing <code className="rounded bg-muted px-1 py-0.5 font-mono text-xs">.env</code> alone
                does nothing until they do:
                <pre className="mt-1 overflow-x-auto rounded-lg bg-muted p-3 font-mono text-xs">
                  docker compose up -d
                </pre>
              </li>
              <li>
                Register the webhook once, from anywhere that can reach the internet — this is
                what tells Telegram where to send messages. Needs a real{" "}
                <code className="rounded bg-muted px-1 py-0.5 font-mono text-xs">https://</code>{" "}
                site address; Telegram&rsquo;s own servers have to be able to reach it, so it
                won&rsquo;t work against <code className="rounded bg-muted px-1 py-0.5 font-mono text-xs">
                  http://localhost
                </code>
                :
                <pre className="mt-1 overflow-x-auto rounded-lg bg-muted p-3 font-mono text-xs">
                  {"curl \"https://api.telegram.org/bot<TOKEN>/setWebhook?url=<SITE_URL>/api/telegram/webhook\""}
                </pre>
              </li>
            </ol>
            <p>
              Still seeing "Telegram notifications aren&rsquo;t configured on this
              installation" after all four steps? The two usual culprits are a typo in the
              username (no <code className="rounded bg-muted px-1 py-0.5 font-mono text-xs">@</code>, exact case) or
              the stack not having actually restarted.
            </p>
            <p>
              Email works the same way, with <code className="rounded bg-muted px-1 py-0.5 font-mono text-xs">SMTP_HOST</code> and
              friends — see the README that came with this installation for the full list of
              settings, backups, and everything else about running it.
            </p>
          </Section>
        </div>
      </div>
    </>
  );
}

function Section({
  id,
  title,
  children,
}: {
  id: string;
  title: string;
  children: React.ReactNode;
}) {
  const Icon = ICON_FOR[id];
  return (
    <section id={id} className="scroll-mt-4 space-y-3">
      <h2 className="flex items-center gap-2 text-lg font-semibold">
        <Icon className="size-4 text-muted-foreground" />
        {title}
      </h2>
      {children}
    </section>
  );
}

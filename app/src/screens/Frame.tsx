import type { ReactNode } from "react";
import { Button, Link } from "react-aria-components";
import { Rooster } from "../brand/Rooster";
import { Icon, type IconName } from "../parts/Icon";
import { useWords } from "../words";

export type Section = "tasks" | "agents" | "projects" | "report";
const SECTIONS: [Section, string, IconName][] = [["tasks", "#/", "tasks"], ["agents", "#/agents", "agents"], ["projects", "#/projects", "projects"], ["report", "#/report", "report"]];

type Props = {
  /** none: the settings and the notifications belong to no section */ section?: Section; title: string; text?: string; waiting: number; notices: number; paused: boolean; dim?: boolean; offline?: boolean; /** as `offline`, said above the page, where nothing can be changed then */ offlineSince?: string; /** nothing is changed here, so it works without the engine too */ reads?: boolean;
  /** a screen inside of a section: where Back leads */ back?: { label: string; href: string };
  /** without the rooster, and lower: every screen but the tasks */ low?: boolean;
  /** the first start: there is nothing to pause or to add yet */ bare?: boolean;
  scope?: ReactNode; onPause: () => void; onAdd: () => void; children: ReactNode;
};

/** What every top screen has: the sections, the pause, adding a task, the notifications, the settings; on a phone the sections are at the bottom. */
export function Frame({ section, title, text, waiting, notices, paused, dim, offlineSince, offline = !!offlineSince, reads, back, low, bare, scope, onPause, onAdd, children }: Props) {
  const words = useWords();
  const badge = (count: number) => count > 0 && <span className="badge" aria-hidden="true">{count}</span>;
  const pause = paused ? words.pause.resume : words.pause.button;
  return (
    <>
      <header className="top" data-inside={back ? true : undefined} data-low={low || undefined} data-bare={bare || undefined} data-dim={dim || undefined}>
        <div className="scene" />
        <div className="wide">
          <div className="bar">
            <Link href="#/" className="logo" aria-label={words.nav.home}>kochet<i /></Link>
            <nav className="sections" aria-label={words.nav.label}>
              {SECTIONS.map(([id, href, icon]) => (
                <Link key={id} href={href} aria-current={id === section ? "page" : undefined} aria-label={id === "tasks" && waiting ? `${words.nav.tasks}, ${words.nav.waiting(waiting)}` : undefined}><Icon name={icon} /><span>{words.nav[id]}</span>{id === "tasks" && badge(waiting)}</Link>
              ))}
            </nav>
            <div className="tools">
              {!bare && <><Button aria-label={pause} onPress={onPause} isDisabled={offline}><Icon name={paused ? "play" : "pause"} /><span className="word">{pause}</span></Button>
              <Button aria-label={words.queue.add} onPress={onAdd} isDisabled={offline}><Icon name="plus" /><span className="word">{words.queue.add}</span></Button></>}
              <Link href="#/notifications" aria-label={notices ? `${words.nav.notices}, ${words.nav.waiting(notices)}` : words.nav.notices}><Icon name="bell" />{badge(notices)}</Link>
              <Link href="#/settings" aria-label={words.nav.settings}><Icon name="settings" /></Link>
            </div>
          </div>
          {back && <Link className="back" href={back.href}><Icon name="back" />{back.label}</Link>}
          <div aria-live="polite"><h1>{title}</h1>{text && <p className="under">{text}</p>}</div>
          {scope}
        </div>
        {!low && <Rooster />}
      </header>
      <main className="wide body">{offlineSince && <p className="service" role="status">{words.head.noEngine(offlineSince)}</p>}<fieldset className="all" disabled={!!offlineSince && !reads}>{children}</fieldset></main>
    </>
  );
}

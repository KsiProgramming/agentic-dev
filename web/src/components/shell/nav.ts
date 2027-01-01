import {
  BookOpenIcon,
  ChartLineIcon,
  HistoryIcon,
  InboxIcon,
  LayoutTemplateIcon,
  ScrollTextIcon,
  SettingsIcon,
  WorkflowIcon,
  WrenchIcon,
  type LucideIcon,
} from "lucide-react";

import { shortId } from "@/components/display/short-id";
import { SETTINGS_PAGES } from "@/settings/pages";

export interface NavItem {
  href: string;
  label: string;
  icon: LucideIcon;
}

/** The sidebar's sections, in display order. Every page lives under one of them. */
export const NAV_ITEMS: readonly NavItem[] = [
  { href: "/inbox", label: "Inbox", icon: InboxIcon },
  { href: "/runs", label: "Runs", icon: HistoryIcon },
  { href: "/workflows", label: "Workflows", icon: WorkflowIcon },
  { href: "/evals", label: "Evals", icon: ChartLineIcon },
  { href: "/templates", label: "Templates", icon: LayoutTemplateIcon },
  { href: "/tools", label: "Tools", icon: WrenchIcon },
  { href: "/skills", label: "Skills", icon: BookOpenIcon },
  { href: "/settings", label: "Settings", icon: SettingsIcon },
  { href: "/audit", label: "Audit log", icon: ScrollTextIcon },
];

/** Whether `href`'s section contains `pathname`: `/runs/abc` is under Runs, `/runsx` is not. */
export function isActive(pathname: string, href: string): boolean {
  return pathname === href || pathname.startsWith(`${href}/`);
}

export interface Crumb {
  label: string;
  /** Absent on the current page. */
  href?: string;
  /** The full value when `label` is shortened (an id), shown as a tooltip. */
  title?: string;
  /** Ids and paths use the mono font. */
  mono?: boolean;
}

/** Ids longer than this are cut to their first 8 characters in breadcrumbs. */
const LONG_SEGMENT = 12;

/** Sections whose ids are readable slugs, shown in full (`Workflows › generate-docs`, 5.8; `Tools › lookup-owner`, 15.7; `Skills › module-brief`, 15.6). */
const READABLE_IDS: readonly string[] = ["/workflows", "/tools", "/skills"];

/** Breadcrumbs for a path: the section, then the item inside it, if any (`Runs › 1a2b3c4d`, or
 * `Settings › Integrations` for a settings sub-page). */
export function breadcrumbsFor(pathname: string): Crumb[] {
  const section = NAV_ITEMS.find((item) => isActive(pathname, item.href));
  if (!section) return [];
  const connection = /^\/tools\/connections\/([^/]+)/.exec(pathname)?.[1];
  if (connection !== undefined) {
    return [
      { label: section.label, href: section.href },
      { label: "Connections", href: "/tools?tab=connections" },
      { label: decodeURIComponent(connection), mono: true },
    ];
  }
  const prompt = /^\/tools\/prompts\/([^/]+)/.exec(pathname)?.[1];
  if (prompt !== undefined) {
    return [
      { label: section.label, href: section.href },
      { label: "Prompts", href: "/tools?tab=prompts" },
      { label: decodeURIComponent(prompt), mono: true },
    ];
  }
  const evaluated = /^\/evals\/(?:workflows|templates)\/([^/]+)/.exec(pathname)?.[1];
  if (evaluated !== undefined) {
    return [
      { label: section.label, href: section.href },
      { label: decodeURIComponent(evaluated), mono: true },
    ];
  }
  const drafted = /^\/(?:tools|skills)\/drafts\/([^/]+)/.exec(pathname)?.[1];
  if (drafted !== undefined) {
    const id = decodeURIComponent(drafted);
    return [
      { label: section.label, href: section.href },
      { label: "Draft" },
      { label: shortId(id), title: id, mono: true },
    ];
  }
  const rest = pathname.slice(section.href.length + 1).split("/")[0];
  if (!rest) return [{ label: section.label }];
  const segment = decodeURIComponent(rest);
  const page = section.href === "/settings" && SETTINGS_PAGES.find((p) => p.segment === segment);
  if (page) return [{ label: section.label, href: section.href }, { label: page.label }];
  const readable = READABLE_IDS.includes(section.href);
  const short = !readable && segment.length > LONG_SEGMENT ? shortId(segment) : segment;
  return [
    { label: section.label, href: section.href },
    { label: short, title: short === segment ? undefined : segment, mono: true },
  ];
}

import {
  BookOpenIcon,
  BugIcon,
  ClipboardCheckIcon,
  FileTextIcon,
  FlaskConicalIcon,
  GitPullRequestIcon,
  LayersIcon,
  LayoutTemplateIcon,
  ListChecksIcon,
  MessageSquareTextIcon,
  PackageIcon,
  RocketIcon,
  ScanSearchIcon,
  SearchIcon,
  ShieldCheckIcon,
  UsersIcon,
  WorkflowIcon,
  WrenchIcon,
  type LucideIcon,
} from "lucide-react";

/** Icons for the templates we know; others (and runs with no template) get a generic one. */
const ICONS: Record<string, LucideIcon> = {
  "generate-docs": FileTextIcon,
  "audit-codebase": ScanSearchIcon,
  "plan-build-review": UsersIcon,
  sdd: ClipboardCheckIcon,
  "long-build": ListChecksIcon,
  "jira-issue-answer": MessageSquareTextIcon,
};

/** The icon of template `id`: on its gallery card and in the header of its runs. */
export function templateIcon(id: string | null | undefined): LucideIcon {
  return (id ? ICONS[id] : undefined) ?? LayoutTemplateIcon;
}

/** The icons a person may give a published template (15.2): the engine's `TEMPLATE_ICONS`, in the
 * same order. The server accepts only these names, so one never reaches the page as free text. */
export const TEMPLATE_ICON_CHOICES: readonly { name: string; label: string; icon: LucideIcon }[] = [
  { name: "file-text", label: "Document", icon: FileTextIcon },
  { name: "shield-check", label: "Shield", icon: ShieldCheckIcon },
  { name: "bug", label: "Bug", icon: BugIcon },
  { name: "git-pull-request", label: "Pull request", icon: GitPullRequestIcon },
  { name: "wrench", label: "Wrench", icon: WrenchIcon },
  { name: "flask-conical", label: "Flask", icon: FlaskConicalIcon },
  { name: "book-open", label: "Book", icon: BookOpenIcon },
  { name: "rocket", label: "Rocket", icon: RocketIcon },
  { name: "search", label: "Search", icon: SearchIcon },
  { name: "package", label: "Package", icon: PackageIcon },
  { name: "layers", label: "Layers", icon: LayersIcon },
  { name: "workflow", label: "Workflow", icon: WorkflowIcon },
];

/** The icon a published template chose by `name`; a generic one for a name this build does not
 * know. */
export function publishedTemplateIcon(name: string | null | undefined): LucideIcon {
  return TEMPLATE_ICON_CHOICES.find((c) => c.name === name)?.icon ?? LayoutTemplateIcon;
}

"use client";

import { BookOpenIcon } from "lucide-react";
import Link from "next/link";

import { RelativeTime } from "@/components/display";
import { Badge } from "@/components/ui/badge";
import { Card } from "@/components/ui/card";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

import type { SkillSummary } from "./api";
import { skillHref } from "./links";

/** The highest published version, or "Draft": a skill never published has none, whatever the
 * API's other flags say (lesson 26). */
function Published({ skill }: { skill: SkillSummary }) {
  return skill.published_version === null ? (
    <Badge variant="outline" className="text-foreground">
      Draft
    </Badge>
  ) : (
    <span className="text-foreground-secondary">
      Published <span className="tabular-nums">v{skill.published_version}</span>
    </span>
  );
}

function SkillLink({ skill }: { skill: SkillSummary }) {
  return (
    <Link
      href={skillHref(skill.skill_id)}
      className="min-w-0 truncate font-mono text-meta text-foreground hover:underline"
    >
      {skill.skill_id}
    </Link>
  );
}

const fileCount = (n: number) => (n === 1 ? "1 file" : `${n} files`);

function Description({ skill }: { skill: SkillSummary }) {
  return (
    <span className="line-clamp-2 text-meta text-foreground-secondary">{skill.description}</span>
  );
}

/** The workspace's skills: a table from `md`, cards below. */
export function SkillsList({ skills, now }: { skills: SkillSummary[]; now?: number }) {
  return (
    <>
      <div className="hidden md:block">
        <Table aria-label="Skills">
          <TableHeader>
            <TableRow>
              <TableHead className="w-56">Skill</TableHead>
              <TableHead>Description</TableHead>
              <TableHead className="w-24">Latest</TableHead>
              <TableHead className="w-36">Published</TableHead>
              <TableHead className="w-24">Files</TableHead>
              <TableHead className="w-28">Updated</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {skills.map((skill) => (
              <TableRow key={skill.skill_id} data-skill-id={skill.skill_id}>
                <TableCell>
                  <SkillLink skill={skill} />
                </TableCell>
                <TableCell className="max-w-0 whitespace-normal">
                  <Description skill={skill} />
                </TableCell>
                <TableCell className="text-foreground-secondary tabular-nums">
                  v{skill.latest_version}
                </TableCell>
                <TableCell>
                  <Published skill={skill} />
                </TableCell>
                <TableCell className="text-foreground-secondary tabular-nums">
                  {skill.files}
                </TableCell>
                <TableCell className="text-foreground-secondary">
                  <RelativeTime iso={skill.updated_at} now={now} focusable={false} />
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
      <ul aria-label="Skills" className="flex flex-col gap-2 md:hidden">
        {skills.map((skill) => (
          <li key={skill.skill_id}>
            <Card size="sm" data-skill-id={skill.skill_id} className="gap-2 px-3">
              <span className="flex min-w-0 items-center gap-2">
                <BookOpenIcon
                  aria-hidden="true"
                  className="size-4 shrink-0 text-foreground-secondary"
                />
                <SkillLink skill={skill} />
              </span>
              <Description skill={skill} />
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-caption text-foreground-secondary">
                <span className="tabular-nums">Latest v{skill.latest_version}</span>
                <Published skill={skill} />
                <span>{fileCount(skill.files)}</span>
                <RelativeTime iso={skill.updated_at} now={now} focusable={false} />
              </div>
            </Card>
          </li>
        ))}
      </ul>
    </>
  );
}

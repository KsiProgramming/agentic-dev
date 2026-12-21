import { LayoutTemplateIcon } from "lucide-react";

import { Badge } from "@/components/ui/badge";

/** A workflow, or one of its versions, that the workspace's gallery offers as a template (15.2).
 * Neutral: colour is for status only. */
export function TemplateBadge() {
  return (
    <Badge variant="secondary" className="h-5 px-1.5" data-testid="template-badge">
      <LayoutTemplateIcon aria-hidden="true" data-icon="inline-start" />
      Template
    </Badge>
  );
}

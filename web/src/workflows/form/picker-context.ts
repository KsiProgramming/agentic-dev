import type { BuilderFormContext } from "./workflow-ref-field";
import type { SkillPickerContext } from "./skills-field";

/** Where a field that looks things up reads from: the builder gives the workspace, the rerun
 * sheet gives it with the skill picker. */
export function pickerPlace(formContext: unknown): { workspaceId: string; baseUrl?: string } {
  const context = formContext as
    (Partial<BuilderFormContext> & { skillPicker?: SkillPickerContext }) | undefined;
  return {
    workspaceId: context?.skillPicker?.workspaceId ?? context?.workspaceId ?? "",
    baseUrl: context?.skillPicker?.baseUrl,
  };
}

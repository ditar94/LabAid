/**
 * Placeholder shown when a list has nothing in it yet, so an empty screen reads as "nothing
 * here" rather than "still loading".
 */

import type { LucideIcon } from "lucide-react";

interface Props {
  icon?: LucideIcon;
  title: string;
  description?: string;
}

/** Icon, title and an optional line telling the user what to do next. */
export default function EmptyState({ icon: Icon, title, description }: Props) {
  return (
    <div className="empty-state">
      {Icon && <Icon className="empty-state-icon" />}
      <div className="empty-state-title">{title}</div>
      {description && <div className="empty-state-desc">{description}</div>}
    </div>
  );
}

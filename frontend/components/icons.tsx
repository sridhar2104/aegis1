// One line-icon set (Lucide) for every pictogram, so the UI renders the same on Windows, macOS and phones.
import { CloudLightning, Plane, PlaneTakeoff, TrafficCone, TrainFront, Waves, type LucideIcon, type LucideProps } from "lucide-react";

export const SCENARIO_ICON: Record<string, LucideIcon> = {
  storm: CloudLightning,
  signal: TrafficCone,
  flood: Waves,
  engine: Plane,
  flights: PlaneTakeoff,
  trains: TrainFront,
};

/** Icon for a disruption, by kind and planning profile. */
export function eventIconOf(d: any): LucideIcon {
  if (d.kind === "weather") return CloudLightning;
  if (d.kind === "status") return d.segment ? TrainFront : PlaneTakeoff;
  if (d.profile === "air_closure") return Waves;
  if (d.profile === "aircraft_grounded") return Plane;
  return TrafficCone;
}

export function EventIcon({ d, ...props }: { d: any } & LucideProps) {
  const I = eventIconOf(d);
  return <I aria-hidden="true" {...props} />;
}

/** Flight or train glyph for tables and itinerary rows. */
export function ModeIcon({ mode, ...props }: { mode: string } & LucideProps) {
  const I = mode === "train" ? TrainFront : Plane;
  return <I aria-hidden="true" {...props} />;
}

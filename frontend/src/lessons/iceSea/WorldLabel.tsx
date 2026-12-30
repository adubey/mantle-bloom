import { t } from "../i18n";
import type { World } from "./iceSeaModel";

export function WorldLabel({ id }: { id: World }) {
  return <span className="ice-world" data-ppm={id}>{t(id === "400" ? "iceSea.reference" : "iceSea.double")}</span>;
}

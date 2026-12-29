import { formatNumber, t } from "../i18n";
import { change, chartScale, lastYear, measurement, worlds, type Metric, type Pair, type World } from "./iceSeaModel";

export function WorldLabel({ id }: { id: World }) {
  return <span className="ice-world" data-ppm={id}>{t(id === "400" ? "iceSea.reference" : "iceSea.double")}</span>;
}

interface Props {
  pair: Pair;
  year: number;
  focus?: World;
}

function Plot({ pair, year, focus, metric }: Props & { metric: Metric }) {
  const limit = chartScale(pair, metric);
  const title = t(metric === "ice_km3" ? "iceSea.ice" : "iceSea.sea");
  const ids = focus ? [focus] : worlds;
  const x = (time: number) => time / lastYear * 100;
  const y = (value: number) => 50 - value / limit * 50;
  const series = ids.map((id) => {
    const run = pair.runs[id];
    const value = change(run, year)[metric];
    const points = run.points.filter((p) => p.year <= year)
      .map((p) => [x(p.year), y(p[metric] - run.points[0][metric])].join(",")).join(" ");
    return { id, value, points };
  });
  return (
    <figure className="ice-chart">
      <figcaption aria-live="polite" aria-atomic="true">
        <strong>{title}</strong>
        {series.map(({ id, value }) => (
          <span key={id}><WorldLabel id={id} /> {measurement(metric, value)}</span>
        ))}
      </figcaption>
      <div className="ice-plot" aria-hidden="true">
        {[limit, 0, -limit].map((n) => (
          <div key={n} className="ice-grid" style={{ top: y(n) + "%" }}>
            <span>{measurement(metric, n)}</span>
          </div>
        ))}
        {[0, 250, 500, 750, lastYear].map((time) => (
          <span className="ice-tick" key={time} style={{ left: x(time) + "%" }}>{formatNumber(time)}</span>
        ))}
        <div className="ice-cursor" style={{ left: x(year) + "%" }} />
        {series.map(({ id, value, points }) => (
          <div data-ppm={id} key={id}>
            <svg viewBox="0 0 100 100" preserveAspectRatio="none">
              <polyline points={points} fill="none" stroke="currentColor" strokeWidth={3}
                vectorEffect="non-scaling-stroke" strokeDasharray={id === "800" ? "8 4" : undefined} />
            </svg>
            <span className="ice-marker" style={{ left: x(year) + "%", top: y(value) + "%" }} />
          </div>
        ))}
      </div>
      <div className="ice-axis">{t("iceSea.axis")}</div>
    </figure>
  );
}

export function Charts(props: Props) {
  return (
    <>
      <h2>{t("iceSea.at", { year: formatNumber(props.year) })}</h2>
      <div className="lesson-note">{t("iceSea.zero")}</div>
      <Plot {...props} metric="ice_km3" />
      <Plot {...props} metric="level_m" />
      <div className="lesson-note">{t("iceSea.iceNote")}</div>
    </>
  );
}

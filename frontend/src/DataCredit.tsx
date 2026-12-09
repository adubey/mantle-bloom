// The PB2002-derived plate data is ODC-By: whoever uses the app has to be able to see the credit.
export const DATA_SOURCES_URL = "https://github.com/adubey/mantle-bloom/blob/main/docs/related-work.md#data-sources";

export default function DataCredit() {
  return (
    <div style={{ fontSize: 11, color: "#999", marginTop: 6 }}>
      Earth data: Bird (2003) PB2002 plate boundaries via Hugo Ahlenius and Nordpil (
      <a href="https://opendatacommons.org/licenses/by/1-0/" target="_blank" rel="noreferrer">ODC-By</a>
      ), NNR-MORVEL56 (Argus et al., 2011) and Natural Earth.{" "}
      <a href={DATA_SOURCES_URL} target="_blank" rel="noreferrer">Data sources</a>
    </div>
  );
}

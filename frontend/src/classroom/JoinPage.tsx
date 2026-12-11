// The join page with its styles; split from JoinApp so tests can load the component under node.
import JoinApp from "./JoinApp";
import "../lessons/lessons.css";
import "./classroom.css";

export default function JoinPage() {
  return <JoinApp />;
}

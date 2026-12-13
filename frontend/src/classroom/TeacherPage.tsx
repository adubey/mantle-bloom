// The teacher page with its styles. Split from TeacherApp so the component can be tested
// under node, which cannot load .css files.
import TeacherApp from "./TeacherApp";
import "../lessons/lessons.css";
import "./classroom.css";

export default function TeacherPage() {
  return <TeacherApp />;
}

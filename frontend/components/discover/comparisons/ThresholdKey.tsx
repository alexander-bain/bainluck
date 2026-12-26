import { ArrowDown } from "lucide-react";
import styles from "./thresholdKey.module.css";

// The smallest three-column cards have about 50px per heading. Move long
// labels together so every threshold is visible before the reader sorts.
export function needsKey(columns: string[]) {
  return columns.length > 1 && columns.some(text =>
    text.length > 10 || text.split(" ").some(word => word.length > 6)
  );
}

export function columnLetter(index: number) {
  return String.fromCharCode(65 + index);
}

// Only group the whole digits for display. Keep the sign, decimal places
// and unit verbatim, including quantities beyond Number's safe range.
function readable(text: string) {
  return text.replace(/^[<>≤≥] -?\d{4,}/, part => part.replace(/\B(?=(\d{3})+$)/g, ","));
}

export function ThresholdKey({ columns, column, onSort }: {
  columns: string[];
  column: number;
  onSort: (index: number) => void;
}) {
  return (
    <div role="group" aria-label="Sort by chance" className={styles.key}>
      {columns.map((text, index) => (
        <button key={text} type="button" aria-pressed={column === index}
          onClick={() => onSort(index)}>
          <span className={styles.letter}>{columnLetter(index)}</span>
          <span>{readable(text)}</span>
          <span aria-hidden>{column === index ? <>Sorted <ArrowDown size={14} /></> : "Sort"}</span>
        </button>
      ))}
    </div>
  );
}

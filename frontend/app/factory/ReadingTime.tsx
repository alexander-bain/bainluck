import { time } from "./activity";
import styles from "./factory.module.css";

export default function ReadingTime({ at }: { at: string }) {
  return <time className={styles.readingTime} dateTime={at}>{time(at)} PT</time>;
}

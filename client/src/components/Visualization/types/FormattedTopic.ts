export default interface FormattedTopic {
    ix: number;
    text: string;
    x: number;
    y: number;
    fontSize: number;
    start: number | null;
    end: number | null;
    topic_id: number;
    hierarchy_level?: number;
}

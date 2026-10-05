export default interface Topic {
    x: number;
    y: number;
    ranking: number;
    end: string | null;
    topic_id: number;
    id: number;
    text: string;
    start: string | null;
    dataset_id: number;
    reducer_id: number;
    // How the topic was produced: per-item LLM extraction ('bottom_up') or
    // cluster labelling ('top_down'). null/undefined = legacy row from before
    // the tag existed — treated as matching either labelling mode.
    extraction_method?: 'top_down' | 'bottom_up' | null;
}

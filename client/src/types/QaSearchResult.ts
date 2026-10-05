// QaSearchResult.ts

interface Source {
  id: number;
  title: string;
  text: string;
  link?: string;
  similarity: number;
}

interface ToolTraceEntry {
  name: string;
  input: Record<string, any>;
}

// Inline citation: marker [n] in generated_answer → this object.
export interface Citation {
  n: number;
  object_id: number;
  title: string;
  // Source document URL (Object.link). Used by the chat-only kiosk mode to
  // render citations as title links that open the document in a new tab.
  link?: string;
}

// Inline topic reference: marker [[T:n]] in generated_answer → a clickable
// chip that highlights this cluster's member points on the map (ADR-062).
export interface TopicRef {
  n: number;
  cluster_id: number;
  label: string;
  object_ids: number[];
  centroid?: { x: number | null; y: number | null };
}

// Declarative view-control directive the agent emitted (ADR-062 / ADR-065).
// Applied to the map via applyAgentActions(). Params are per-type and
// optional; every directive is validated server-side before it reaches here.
export interface UiAction {
  type:
    | 'set_timeline_range'
    | 'set_color_by'
    | 'set_size_by'
    | 'semantic_search'
    | 'keyword_matches'
    | 'set_metadata_filter'
    | 'clear_metadata_filters'
    | 'highlight_topic'
    | 'focus_object'
    | 'play_timeline'
    | 'set_semantic_axes'
    | 'set_clustering_view'
    | 'reset_view'
    | 'show_convergence'
    | 'open_panel'
    | 'navigate_to_dataset'
    | string;
  rationale?: string;
  start?: number; // set_timeline_range / play_timeline (epoch ms or id units)
  end?: number; // set_timeline_range / play_timeline
  field?: string; // set_color_by / set_size_by / set_metadata_filter
  field_type?: 'continuous' | 'discrete' | null;
  query?: string; // semantic_search / keyword_matches
  object_ids?: number[]; // keyword_matches / highlight_topic
  object_id?: number; // focus_object
  cluster_id?: number; // highlight_topic
  label?: string; // highlight_topic
  filter_kind?: 'numeric' | 'categorical'; // set_metadata_filter
  min?: number; // set_metadata_filter (numeric)
  max?: number; // set_metadata_filter (numeric)
  data_min?: number; // set_metadata_filter (numeric)
  data_max?: number; // set_metadata_filter (numeric)
  values?: string[]; // set_metadata_filter (categorical)
  all_values?: string[]; // set_metadata_filter (categorical)
  x_axis?: string; // set_semantic_axes ('time' puts time on x)
  y_axis?: string; // set_semantic_axes
  method?: string; // set_clustering_view
  mode?: string; // show_convergence ('convergence' | 'gap')
  weight_by?: string; // show_convergence ('none' | 'value' | 'trl' | 'both')
  panel?: string; // open_panel (settings | metadata_filters | list_view | workbench | comparative_dataset | projection_transform)
  dataset_id?: number; // navigate_to_dataset
  slug?: string; // navigate_to_dataset (route is /{slug})
  dataset_name?: string; // navigate_to_dataset
}

interface QaSearchResult {
  top_object_ids: number[];
  generated_answer: string;
  sources: Source[];
  // Agentic QA (/qa-agent, ADR-061) extras — absent on the /qa-search fallback.
  citations?: Citation[];
  cited_object_ids?: number[];
  tool_trace?: ToolTraceEntry[];
  usage?: Record<string, number>;
  model_id?: string;
  stop?: string;
  iterations?: number;
  // Agentic UI actions (ADR-062) — absent on the /qa-search fallback.
  topic_refs?: TopicRef[];
  ui_actions?: UiAction[];
}

export default QaSearchResult;

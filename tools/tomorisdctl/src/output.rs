use crate::Adapter;
use serde_json::json;

const NAME: &str = "Tomori microSD Express M.2";

fn printable(text: &str) -> String {
    text.chars()
        .map(|ch| if ch.is_control() { '�' } else { ch })
        .collect()
}

pub(crate) fn listing(adapters: &[Adapter], json_output: bool) -> String {
    if json_output {
        let entries: Vec<_> = adapters.iter().map(|a| json!({
            "name": NAME, "location": a.location, "models": a.models, "identification": "layout"
        })).collect();
        return json!({"adapters":entries}).to_string();
    }
    if adapters.is_empty() {
        return "No matching A7 adapter found.".into();
    }
    adapters
        .iter()
        .map(|a| {
            let mut text = format!("{NAME}  {}  (layout match)", printable(&a.location));
            if a.models.is_empty() {
                text.push_str("\n  Card: empty");
            }
            for model in &a.models {
                text.push_str("\n  Card: ");
                text.push_str(
                    &model
                        .as_deref()
                        .map(printable)
                        .unwrap_or_else(|| "present, model unavailable".into()),
                );
            }
            text
        })
        .collect::<Vec<_>>()
        .join("\n")
}

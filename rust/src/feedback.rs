//! Types for [`Client::feedback`](crate::Client::feedback), `POST /v1/feedback`.

use serde::{Deserialize, Serialize};

use crate::client::RequestOptions;

/// The target types the API knows today. The API may add types: any string
/// is sent as given.
pub mod feedback_types {
    /// A search, rated by its response's `srh_` id (or a Time Machine `tmc_` id).
    pub const SEARCH: &str = "search";
    /// A fetch, rated by its response's `fch_` id (or a Time Machine `tmc_` id).
    pub const FETCH: &str = "fetch";
    /// Your own session id: did the task succeed with Keenable's help.
    pub const SESSION: &str = "session";
    /// A monitor, by its `mon_` id.
    pub const MONITOR: &str = "monitor";
    /// A monitor delivery, by its `dlv_` id.
    pub const DELIVERY: &str = "delivery";
}

/// The ratings the API knows today. The API may add values: any string is
/// sent as given.
pub mod feedback_ratings {
    /// It gave you what you needed.
    pub const POSITIVE: &str = "positive";
    /// It did not.
    pub const NEGATIVE: &str = "negative";
}

/// The search, fetch, session, monitor or delivery being rated.
///
/// `id` is a search's `srh_` id or a fetch's `fch_` id (a Time Machine `tmc_`
/// id for either), your `session_id`, a
/// monitor's `mon_` id or a delivery's `dlv_` id.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct FeedbackTarget {
    /// One of [`feedback_types`], or a type the API added later.
    #[serde(rename = "type")]
    pub target_type: String,
    /// The id of the thing rated.
    pub id: String,
}

impl FeedbackTarget {
    /// A target of any type, sent as given.
    pub fn new(target_type: impl Into<String>, id: impl Into<String>) -> Self {
        Self {
            target_type: target_type.into(),
            id: id.into(),
        }
    }

    /// A search, by its response's `srh_` id (or a Time Machine `tmc_` id).
    pub fn search(id: impl Into<String>) -> Self {
        Self::new(feedback_types::SEARCH, id)
    }

    /// A fetch, by its response's `fch_` id (or a Time Machine `tmc_` id).
    pub fn fetch(id: impl Into<String>) -> Self {
        Self::new(feedback_types::FETCH, id)
    }

    /// A session, by your own session id.
    pub fn session(session_id: impl Into<String>) -> Self {
        Self::new(feedback_types::SESSION, session_id)
    }

    /// A monitor, by its `mon_` id.
    pub fn monitor(monitor_id: impl Into<String>) -> Self {
        Self::new(feedback_types::MONITOR, monitor_id)
    }

    /// A delivery, by its `dlv_` id.
    pub fn delivery(delivery_id: impl Into<String>) -> Self {
        Self::new(feedback_types::DELIVERY, delivery_id)
    }
}

/// A verdict on one result, named by its id.
///
/// `id` is a [`SearchResult::id`](crate::SearchResult::id), a fetched
/// [`Page::id`](crate::Page::id) (`<target id>.<n>`) or a delivery result's
/// id. It judges the result as shown: was the page relevant at that rank, and
/// were the title and snippet right. A result left out is not judged.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct FeedbackResultLabel {
    /// The result's id. Sent as given for the API to check.
    pub id: String,
    /// One of [`feedback_ratings`], or a value the API added later.
    pub rating: String,
}

impl FeedbackResultLabel {
    /// A verdict of any rating, sent as given.
    pub fn new(id: impl Into<String>, rating: impl Into<String>) -> Self {
        Self {
            id: id.into(),
            rating: rating.into(),
        }
    }

    /// The result with this id helped.
    pub fn positive(id: impl Into<String>) -> Self {
        Self::new(id, feedback_ratings::POSITIVE)
    }

    /// The result with this id did not help.
    pub fn negative(id: impl Into<String>) -> Self {
        Self::new(id, feedback_ratings::NEGATIVE)
    }
}

/// The optional arguments to [`Client::feedback_with`](crate::Client::feedback_with).
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct FeedbackOptions {
    /// Up to 100 verdicts on single results, for search, fetch and delivery
    /// targets, each id at most once. Empty is unset and not sent.
    pub results: Vec<FeedbackResultLabel>,
    /// Up to 2,000 characters on what went wrong or right. Never put keys or
    /// other secrets in it: the API refuses them (`feedback_contains_secret`).
    /// `None` or `""` is unset and not sent.
    pub comment: Option<String>,
    /// This call's timeout, retry budget and headers.
    pub request: RequestOptions,
}

/// The request body: target and rating as given, results and comment only
/// when set. Field names come from the public types' own `Serialize`.
#[derive(Debug, Serialize)]
pub(crate) struct FeedbackBody<'a> {
    target: &'a FeedbackTarget,
    rating: &'a str,
    #[serde(skip_serializing_if = "no_labels")]
    results: &'a [FeedbackResultLabel],
    #[serde(skip_serializing_if = "Option::is_none")]
    comment: Option<&'a str>,
}

fn no_labels(labels: &&[FeedbackResultLabel]) -> bool {
    labels.is_empty()
}

pub(crate) fn feedback_body<'a>(
    target: &'a FeedbackTarget,
    rating: &'a str,
    opts: &'a FeedbackOptions,
) -> FeedbackBody<'a> {
    FeedbackBody {
        target,
        rating,
        results: &opts.results,
        comment: opts.comment.as_deref().filter(|c| !c.is_empty()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::Value;

    fn body_json(target: &FeedbackTarget, rating: &str, opts: &FeedbackOptions) -> Value {
        serde_json::to_value(feedback_body(target, rating, opts)).unwrap()
    }

    #[test]
    fn unset_fields_are_left_out() {
        let target = FeedbackTarget::session("run-42");
        for opts in [
            FeedbackOptions::default(),
            FeedbackOptions {
                comment: Some(String::new()),
                ..Default::default()
            },
        ] {
            assert_eq!(
                body_json(&target, feedback_ratings::POSITIVE, &opts),
                serde_json::json!({"target": {"type": "session", "id": "run-42"}, "rating": "positive"})
            );
        }
    }

    #[test]
    fn results_and_comment_are_sent() {
        let opts = FeedbackOptions {
            results: vec![
                FeedbackResultLabel::negative("rid.1"),
                FeedbackResultLabel::positive("rid.3"),
            ],
            comment: Some("#1 is from 2025.".into()),
            ..Default::default()
        };
        assert_eq!(
            body_json(&FeedbackTarget::search("rid"), "negative", &opts),
            serde_json::json!({
                "target": {"type": "search", "id": "rid"},
                "rating": "negative",
                "results": [{"id": "rid.1", "rating": "negative"}, {"id": "rid.3", "rating": "positive"}],
                "comment": "#1 is from 2025."
            })
        );
    }
}

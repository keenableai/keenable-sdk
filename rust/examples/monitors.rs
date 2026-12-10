//! Create two Live Monitors, one delivering every 10 minutes and one live,
//! read the first one's deliveries, and verify a webhook delivery.
//!
//!     KEENABLE_API_KEY=keen_... cargo run --example monitors

use std::collections::HashMap;

use keenable::{LiveCreateParams, LiveSchedule, LiveSearch};

#[tokio::main]
async fn main() -> Result<(), keenable::Error> {
    let client = keenable::Client::new()?;
    let monitors = client.monitors();

    let funding = monitors
        .create(
            &LiveCreateParams {
                search: LiveSearch {
                    query: "Funding rounds for AI infrastructure startups".into(),
                    ..Default::default()
                },
                min_importance: Some("notable".into()),
                metadata: Some(HashMap::from([("team".into(), "research".into())])),
                ..Default::default()
            },
            None,
        )
        .await?;
    println!("created {}, delivering every 10 minutes", funding.id);

    let breaches = monitors
        .create(
            &LiveCreateParams {
                search: LiveSearch {
                    query: "Data breaches and zero-day exploits".into(),
                    ..Default::default()
                },
                schedule: Some(LiveSchedule::Live),
                ..Default::default()
            },
            None,
        )
        .await?;
    println!("created {}, live", breaches.id);

    let mut after: Option<String> = None;
    loop {
        let page = monitors
            .deliveries(&funding.id, after.as_deref(), None)
            .await?;
        for delivery in page.data {
            for result in &delivery.results {
                println!("{} {} {}", result.importance, result.title, result.url);
            }
            let mut cursor = delivery.next_cursor.clone();
            while let Some(c) = cursor {
                let rest = monitors
                    .delivery_page(&funding.id, &delivery.id, &c)
                    .await?;
                for result in &rest.results {
                    println!("{} {} {}", result.importance, result.title, result.url);
                }
                cursor = rest.next_cursor;
            }
            after = Some(delivery.id);
        }
        if !page.has_more {
            break;
        }
    }

    for id in [&funding.id, &breaches.id] {
        monitors.delete(id).await?;
    }
    Ok(())
}

/// What a webhook endpoint does with a delivery: verify, then act.
#[allow(dead_code)]
fn handle_webhook(
    body: &[u8],
    headers: &keenable::reqwest::header::HeaderMap,
    secret: &str,
) -> u16 {
    match keenable::verify_webhook(body, headers, secret) {
        Ok(event) => {
            if let Some(delivery) = &event.data.delivery {
                for result in &delivery.results {
                    println!("new result: {}", result.url);
                }
            }
            if let Some(monitor) = &event.data.live_monitor {
                println!("{} {}", event.event_type, monitor.status);
            }
            200
        }
        Err(_) => 400,
    }
}

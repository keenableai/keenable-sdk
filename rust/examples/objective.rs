//! Pass the goal behind a search as `objective`, and keep the query short.
//!
//!     cargo run --example objective
//!
//! Set KEENABLE_API_KEY to raise the rate limit; the code stays the same.

use keenable::SearchOptions;

#[tokio::main]
async fn main() -> Result<(), keenable::Error> {
    let client = keenable::Client::new()?;
    let results = client
        .search_with(
            "vercel pro seat price",
            &SearchOptions {
                objective: Some(
                    "I am comparing hosting costs for a 5-person team; \
                     need the current per-seat price, not older blog posts."
                        .into(),
                ),
                ..Default::default()
            },
        )
        .await?;
    for result in &results {
        println!("{}\n  {}", result.url, result.title);
    }
    Ok(())
}

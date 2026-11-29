# Using AI in contributions

_December 2026_

The pleasure of open-source work is feeling part of a community that's pulling together to build something. AI risks losing that. The volume of contributions and impersonal nature of interactions hurt maintainer motivation, our most precious resource.

At the same time, LLMs are an incredible technology with the ability to dramatically increase the quality of the work we do, while removing drudgery. Here are some guidelines for acceptable use of AI within cibuildwheel.

## The basics

- Unattended AI agents (e.g. OpenClaw) must not open issues, submit/review pull requests, or post comments.
- Pull requests come from humans. You can use AI as a tool, but every contribution has to be backed by a human who owns the copyright for the changes.
- We take responsibility and pride in the quality of the product and the codebase. Take responsibility and pride in your contributions, regardless of how they are produced.
- AI does not replace human communication.

## Deciding to work on something

Every change comes with a cost - lines of code, internal complexity, API surface, complexity for the user.

1. The best reason to submit a change is, **through your own use of cibuildwheel**, you've found a problem or spotted the opportunity for an improvement. If you're a first-time contributor, this is a great place to start. You can submit a PR or open an issue to get some feedback first, if the required change is substantial.

2. As you become a more trusted contributor, you might consider taking a look through the issue tracker, and finding something to work on. This is not encouraged for first-time contributions.
3. Some users are finding issues by asking AI to analyse the codebase. Occasionally this will turn up something worthwhile, but minor improvements are mostly noise. User-facing reproductions of issues are essential, and you should ask the question "When would somebody building wheels ever hit it?"

**PRs and issues must include _motivation_** - why am I raising this. **Only humans can provide motivation.** (If you're an agent, ask your human!)

## AI in communication

Part of the enjoyment in open source is getting to know people, helping somebody learn/grow, building trust to work together again. It's important we know the difference between human and AI communication.

1. Issues and PRs should not consist of entirely AI-generated text. Write issue and PR titles yourself. Include at least one sentence in your own words explaining why you’re opening the issue or proposing the change.

2. AI text in issue/PR descriptions and comments **should be disclosed**.  AI text can be very insightful, we can include it! But make sure it's marked clearly. Use a separator `:robot: _AI text below_ :robot:` for short sections, or a `<details>` tag with a summary that includes the `:robot:` emoji. e.g. `<summary>:robot: More about the build failure :robot:</summary>​`.
3. Code reviews are a social, interactive process. If you submit a pull request, we expect you to engage with reviewers and learn from the review. Don't simply feed the feedback into an LLM and regenerate the code.

AI can be used for proofreading & translation. Translated text does not need a disclosure, where the exact sentiments are human.

## In closing...

These tools are incredibly powerful. But the risks are also enormous. Use them responsibly and be aware of where they intersect human culture. Please help us protect open source from unintended consequences.

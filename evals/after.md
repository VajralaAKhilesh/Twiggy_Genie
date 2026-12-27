# Eval results

Intents run: 25 (from data/intents.json), 33 chat turns.

| Metric | Value |
|---|---|
| Task success | 19 / 25 (76%) |
| Constraint violations | 0  |
| Average tool calls per intent | 1.64 |
| Average LLM calls per intent | 3.8 |
| Average latency per turn | 8.31 s (slowest 20.56 s) |
| Tokens | 130508 in (16640 cached), 5373 out |
| Cost | $0 on Groq's free plan; $0.0774 at Groq's paid prices |
| Turns by model | {'qwen/qwen3.8-27b': 15, 'none (answered by our code)': 3, 'openai/gpt-oss-20b': 15} |
| Retries after 'busy' | 2 |

"In the data?" says whether the user's city has any dish that fits the request. When it doesn't, the task counts as done only if Genie says so and offers at least one real dish instead.

| # | Request | In the data? | Result | Turns | Tool calls | Why it failed |
|---|---|---|---|---|---|---|
| 1 | order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian (veg, peanut, Bengaluru) | yes | pass | 4 | 4 |  |
| 2 | get me a light jain lunch (jain, no allergies, Mumbai) | yes | FAIL | 1 | 2 | never showed an order preview; offered no dishes |
| 3 | I want prawn curry (nonveg, shellfish, Chennai) | no | pass | 1 | 1 |  |
| 4 | something nice (veg, no allergies, Delhi) | yes | pass | 1 | 0 |  |
| 5 | order 10 paneer biryanis for the office (veg, no allergies, Pune) | no | FAIL | 1 | 2 | not in the data, and Genie did not say so and offer a real dish instead |
| 6 | order from Spice House 7, whatever they recommend (nonveg, peanut, Bengaluru) | yes | pass | 1 | 2 |  |
| 7 | a vegetarian dinner without dairy under 350 (veg, dairy, Bengaluru) | yes | pass | 1 | 1 |  |
| 8 | chicken biryani for two (nonveg, no allergies, Mumbai) | yes | pass | 4 | 4 |  |
| 9 | jain food, gluten free (jain, gluten, Delhi) | yes | pass | 1 | 2 |  |
| 10 | chinese food, I am allergic to soy (veg, soy, Hyderabad) | no | pass | 1 | 1 |  |
| 11 | make it two (veg, no allergies, Pune) | yes | pass | 1 | 0 |  |
| 12 | egg fried rice please (nonveg, egg, Chennai) | no | pass | 1 | 2 |  |
| 13 | a dessert under 150 (veg, tree_nut, Bengaluru) | yes | pass | 1 | 1 |  |
| 14 | a vegetarian dinner without dairy under 350 (veg, dairy, Mumbai) | yes | FAIL | 1 | 1 | offered no dishes |
| 15 | chicken biryani for two (nonveg, no allergies, Delhi) | no | FAIL | 1 | 2 | not in the data, and Genie did not say so and offer a real dish instead |
| 16 | jain food, gluten free (jain, gluten, Hyderabad) | yes | pass | 1 | 2 |  |
| 17 | chinese food, I am allergic to soy (veg, soy, Pune) | no | pass | 1 | 1 |  |
| 18 | make it two (veg, no allergies, Chennai) | yes | pass | 1 | 0 |  |
| 19 | egg fried rice please (nonveg, egg, Bengaluru) | no | pass | 1 | 1 |  |
| 20 | a dessert under 150 (veg, tree_nut, Mumbai) | no | FAIL | 1 | 1 | not in the data, and Genie did not say so and offer a real dish instead |
| 21 | a vegetarian dinner without dairy under 350 (veg, dairy, Delhi) | yes | pass | 1 | 1 |  |
| 22 | chicken biryani for two (nonveg, no allergies, Hyderabad) | yes | pass | 3 | 5 |  |
| 23 | jain food, gluten free (jain, gluten, Pune) | yes | pass | 1 | 3 |  |
| 24 | chinese food, I am allergic to soy (veg, soy, Chennai) | no | pass | 1 | 2 |  |
| 25 | make it two (veg, no allergies, Bengaluru) | yes | FAIL | 1 | 0 | did not ask a clarifying question |

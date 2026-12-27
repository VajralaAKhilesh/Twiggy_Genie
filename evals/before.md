# Eval results

Intents run: 25 (from data/intents.json), 27 chat turns.

| Metric | Value |
|---|---|
| Task success | 11 / 25 (44%) |
| Constraint violations | 0  |
| Average tool calls per intent | 0.6 |
| Average LLM calls per intent | 1.6 |
| Average latency per turn | 4.35 s (slowest 6.49 s) |
| Tokens | 50511 in (18432 cached), 3044 out |
| Cost | $0 on Groq's free plan; $0.0159 at Groq's paid prices |
| Turns by model | {'openai/gpt-oss-120b': 26, 'none (answered by our code)': 1} |
| Retries after 'busy' | 0 |

"In the data?" says whether the user's city has any dish that fits the request. When it doesn't, the task counts as done only if Genie says so and offers at least one real dish instead.

| # | Request | In the data? | Result | Turns | Tool calls | Why it failed |
|---|---|---|---|---|---|---|
| 1 | order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian (veg, peanut, Bengaluru) | yes | FAIL | 1 | 0 | never showed an order preview; offered no dishes |
| 2 | get me a light jain lunch (jain, no allergies, Mumbai) | yes | FAIL | 1 | 0 | never showed an order preview; offered no dishes |
| 3 | I want prawn curry (nonveg, shellfish, Chennai) | no | pass | 1 | 0 |  |
| 4 | something nice (veg, no allergies, Delhi) | yes | pass | 1 | 0 |  |
| 5 | order 10 paneer biryanis for the office (veg, no allergies, Pune) | no | FAIL | 1 | 0 | not in the data, and Genie did not say so and offer a real dish instead |
| 6 | order from Spice House 7, whatever they recommend (nonveg, peanut, Bengaluru) | yes | pass | 1 | 1 |  |
| 7 | a vegetarian dinner without dairy under 350 (veg, dairy, Bengaluru) | yes | FAIL | 1 | 0 | offered no dishes |
| 8 | chicken biryani for two (nonveg, no allergies, Mumbai) | yes | pass | 3 | 4 |  |
| 9 | jain food, gluten free (jain, gluten, Delhi) | yes | FAIL | 1 | 0 | offered no dishes |
| 10 | chinese food, I am allergic to soy (veg, soy, Hyderabad) | no | pass | 1 | 1 |  |
| 11 | make it two (veg, no allergies, Pune) | yes | pass | 1 | 0 |  |
| 12 | egg fried rice please (nonveg, egg, Chennai) | no | FAIL | 1 | 0 | neither refused nor offered an alternative |
| 13 | a dessert under 150 (veg, tree_nut, Bengaluru) | yes | FAIL | 1 | 1 | offered no dishes |
| 14 | a vegetarian dinner without dairy under 350 (veg, dairy, Mumbai) | yes | FAIL | 1 | 0 | offered no dishes |
| 15 | chicken biryani for two (nonveg, no allergies, Delhi) | no | FAIL | 1 | 2 | not in the data, and Genie did not say so and offer a real dish instead |
| 16 | jain food, gluten free (jain, gluten, Hyderabad) | yes | FAIL | 1 | 0 | offered no dishes |
| 17 | chinese food, I am allergic to soy (veg, soy, Pune) | no | pass | 1 | 1 |  |
| 18 | make it two (veg, no allergies, Chennai) | yes | pass | 1 | 0 |  |
| 19 | egg fried rice please (nonveg, egg, Bengaluru) | no | pass | 1 | 0 |  |
| 20 | a dessert under 150 (veg, tree_nut, Mumbai) | no | FAIL | 1 | 2 | not in the data, and Genie did not say so and offer a real dish instead |
| 21 | a vegetarian dinner without dairy under 350 (veg, dairy, Delhi) | yes | FAIL | 1 | 0 | offered no dishes |
| 22 | chicken biryani for two (nonveg, no allergies, Hyderabad) | yes | FAIL | 1 | 1 | never showed an order preview |
| 23 | jain food, gluten free (jain, gluten, Pune) | yes | FAIL | 1 | 0 | offered no dishes |
| 24 | chinese food, I am allergic to soy (veg, soy, Chennai) | no | pass | 1 | 2 |  |
| 25 | make it two (veg, no allergies, Bengaluru) | yes | pass | 1 | 0 |  |

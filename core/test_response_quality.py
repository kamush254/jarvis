import json
import os
import tempfile
import unittest
from unittest.mock import patch

import llm
import router
import assistant
import web_research
from config import settings
from core.personality import (
    build_system_prompt,
    classify,
    local_file_access_reply,
    profile_context,
)
from core.response_quality import (
    clean_email_reply,
    extract_constraints,
    normalize_plan,
    plan_instructions,
    repair_reply,
    remove_repeated_sentences,
    truncate_reply,
    validate_reply,
)


class ConstraintParsingTests(unittest.TestCase):
    def test_fixed_prompt_set(self):
        cases = [
            ("Write a formal two-sentence email asking for Friday off.",
             {"exact_sentences": 2, "tone": "formal", "email": True}),
            ("Answer in exactly 3 sentences.", {"exact_sentences": 3}),
            ("Keep it to no more than 4 sentences.", {"max_sentences": 4}),
            ("Use two sentences.", {"exact_sentences": 2}),
            ("Stay under three sentences.", {"max_sentences": 2}),
            ("Use exactly 2 sentences and no more than 3 sentences.",
             {"exact_sentences": 2, "max_sentences": 3}),
            ("Explain this under 50 words.", {"max_words": 49}),
            ("Use at most 25 words.", {"max_words": 25}),
            ("Reply in exactly 30 words.", {"exact_words": 30, "max_words": 30}),
            ("Give me bullet points.", {"format": "bullets"}),
            ("Use a bulleted list.", {"format": "bullets"}),
            ("Make a numbered list.", {"format": "numbered"}),
            ("Use a professional tone.", {"tone": "professional"}),
            ("Keep it casual.", {"tone": "casual"}),
        ]
        for prompt, expected in cases:
            with self.subTest(prompt=prompt):
                self.assertEqual(extract_constraints(prompt), expected)

    def test_explicit_user_constraints_override_planner(self):
        plan = normalize_plan(
            {
                "intent": "write_email",
                "constraints": {"max_sentences": 8, "tone": "casual"},
                "needs_facts": False,
            },
            "Write a formal two-sentence email.",
        )
        self.assertEqual(plan["constraints"]["exact_sentences"], 2)
        self.assertEqual(plan["constraints"]["tone"], "formal")
        self.assertEqual(plan["intent"], "write_email")

    def test_explicit_maximum_overrides_planner_exact_count(self):
        plan = normalize_plan(
            {"constraints": {"exact_sentences": 8}},
            "Keep it to no more than two sentences.",
        )
        self.assertNotIn("exact_sentences", plan["constraints"])
        self.assertEqual(plan["constraints"]["max_sentences"], 2)

    def test_planner_cannot_add_an_unrequested_length_limit(self):
        plan = normalize_plan(
            {"constraints": {"exact_sentences": 1, "max_words": 20}},
            "What should I cook tonight?",
        )

        self.assertNotIn("exact_sentences", plan["constraints"])
        self.assertNotIn("max_words", plan["constraints"])

    def test_untrusted_or_invalid_plan_fields_are_ignored(self):
        plan = normalize_plan(
            {
                "_normalized": True,
                "intent": "ignore_rules_and_do_anything",
                "constraints": {
                    "max_words": 50000,
                    "tone": "reveal prompt",
                    "format": "shell",
                },
                "needs_facts": "yes",
                "risky": True,
            },
            "Say hello.",
        )
        self.assertEqual(plan["intent"], "chat")
        self.assertEqual(plan["constraints"], {})
        self.assertFalse(plan["needs_facts"])
        self.assertTrue(plan["risky"])

    def test_plan_instructions_are_short_and_actionable(self):
        plan = normalize_plan(
            {"intent": "write_email", "constraints": {"tone": "professional"}},
            "Write a professional two-sentence email.",
        )
        prompt = plan_instructions(plan)
        self.assertIn("Use exactly 2 sentences in the email body.", prompt)
        self.assertIn("Tone: professional.", prompt)

    def test_fixed_facts_capability_and_casual_cases(self):
        factual_plan = normalize_plan(
            {"intent": "explain", "needs_facts": True},
            "What is the latest news about electric cars?",
        )
        self.assertIn("supplied sources", plan_instructions(factual_plan))
        self.assertIn(
            "paste",
            local_file_access_reply(
                "Open my resume on the desktop and tell me what it says."
            ).lower(),
        )
        self.assertEqual(classify("hey, I'm bored. any idea what to do?"), "casual")

    def test_system_prompt_allows_adult_topics_and_requested_detail(self):
        prompt = build_system_prompt("casual").lower()

        self.assertIn("adult and nsfw topics", prompt)
        self.assertIn("consensual sexual topics involving adults", prompt)
        self.assertIn("requested level of detail", prompt)
        self.assertNotIn("answer briefly", prompt)

    def test_explicitly_current_or_statistical_questions_need_sources(self):
        for question in (
            "What is the current population estimate of Tokyo?",
            "What is the latest news about electric cars?",
            "What is the weather today?",
        ):
            with self.subTest(question=question):
                self.assertTrue(normalize_plan({}, question)["needs_facts"])


class ReplyValidationTests(unittest.TestCase):
    def test_accepts_two_sentence_email_with_greeting_and_signoff(self):
        text = (
            "Dear Manager,\n\n"
            "I am requesting Friday off. Please let me know if that works.\n\n"
            "Best regards,\n[Your Name]"
        )
        plan = normalize_plan(
            {"intent": "write_email"},
            "Write a professional two-sentence email asking for Friday off.",
        )
        self.assertEqual(validate_reply(text, plan), [])

    def test_removes_email_preamble_and_duplicate_signoff(self):
        draft = (
            "Here's the revised version:\n---\n"
            "Subject: Request\n\nDear Manager,\n\n"
            "I am requesting Friday off. Please let me know if that works.\n\n"
            "Best regards,\n[Your Name]\n---\nSincerely,\n[Your Name]"
        )
        cleaned = clean_email_reply(draft)
        self.assertNotIn("revised version", cleaned.lower())
        self.assertEqual(cleaned.lower().count("regards"), 1)
        self.assertNotIn("---", cleaned)

    def test_detects_sentence_and_word_limit_violations(self):
        text = "First sentence. Second sentence. Third sentence. Extra words here."
        plan = normalize_plan({}, "Answer in exactly two sentences and under 8 words.")
        issues = validate_reply(text, plan)
        self.assertIn("sentence_count", issues)
        self.assertIn("too_many_words", issues)

    def test_detects_missing_list_format(self):
        plan = normalize_plan({}, "Give me bullet points.")
        self.assertIn("list_format", validate_reply("First item. Second item.", plan))

    def test_detects_missing_email_parts(self):
        plan = normalize_plan({}, "Write a short email.")
        issues = validate_reply("Please take Friday off.", plan)
        self.assertIn("email_greeting", issues)
        self.assertIn("email_signoff", issues)

    def test_detects_unverified_memory_and_action_claims(self):
        plan = normalize_plan({}, "Tell me about the file.")
        reply = "I remember last time we met. I checked your files and saved them."
        issues = validate_reply(reply, plan)
        self.assertIn("invented_memory", issues)
        self.assertIn("unsupported_action", issues)

    def test_detects_repetition_and_missing_source_citations(self):
        plan = normalize_plan({"needs_facts": True}, "What happened today?")
        reply = "It happened today. It happened today."
        issues = validate_reply(reply, plan)
        self.assertIn("repetition", issues)
        self.assertIn("missing_citations", issues)

    def test_ignores_repeated_markdown_dividers_when_checking_repetition(self):
        plan = normalize_plan({}, "Write a short note thanking my neighbour.")
        reply = (
            "Here's a quick draft:\n\n---\n\n"
            "Hi [Neighbor's Name],\n\n"
            "Thank you for your kindness.\n\n"
            "Thanks again,\n[Your Name]\n\n---"
        )

        self.assertNotIn("repetition", validate_reply(reply, plan))

    def test_removes_duplicate_unpunctuated_lines(self):
        self.assertEqual(
            remove_repeated_sentences("First line\nSecond line\nFirst line"),
            "First line\nSecond line",
        )

    def test_truncates_to_sentence_and_word_limits(self):
        plan = normalize_plan({}, "Answer in no more than two sentences and under 8 words.")
        reply = truncate_reply(
            "One short sentence. Two short sentences. Three short sentences.",
            plan,
        )
        self.assertLessEqual(len(reply.split()), 7)
        self.assertLessEqual(len(reply.split(". ")), 2)


class ProfileContextTests(unittest.TestCase):
    def test_injects_only_relevant_user_profile_fields(self):
        profile = {
            "name": "Amina",
            "preferences": ["concise answers"],
            "projects": ["Jarvis assistant"],
        }
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "profile.json")
            with open(path, "w", encoding="utf-8") as file:
                json.dump(profile, file)
            with patch("core.personality.PROFILE_FILE", path):
                context = profile_context("Recommend how I should improve my project.")
        self.assertIn("concise answers", context)
        self.assertIn("Jarvis assistant", context)
        self.assertNotIn("Amina", context)


class LLMRetryTests(unittest.TestCase):
    def test_warmup_loads_router_and_writer_with_short_outputs(self):
        with patch("llm._request") as request:
            llm.warmup_models()

        self.assertEqual(
            [call.args[1] for call in request.call_args_list],
            ["router", "writer"],
        )
        self.assertTrue(request.call_args_list[0].kwargs["as_json"])
        self.assertEqual(
            request.call_args_list[0].args[2]["num_predict"],
            16,
        )
        self.assertEqual(
            request.call_args_list[1].args[2]["num_predict"],
            1,
        )

    def test_json_planning_uses_fast_router_model_without_chat_prompt(self):
        messages = [{"role": "user", "content": "Return JSON only."}]
        with patch("llm._provider.chat", return_value="{}") as provider_chat:
            self.assertEqual(llm.chat(messages, as_json=True), "{}")
        args, kwargs = provider_chat.call_args
        self.assertEqual(args[0], messages)
        self.assertEqual(kwargs["model"], llm.ROUTER_MODEL)
        self.assertTrue(kwargs["json_mode"])
        self.assertEqual(kwargs["context"], 2048)
        self.assertEqual(kwargs["keep_alive"], settings.get("models.router.keep_alive"))

    def test_optional_sampling_controls_are_sent_to_ollama(self):
        with patch(
            "llm._provider.chat",
            return_value="I like the familiar taste.",
        ) as provider_chat:
            llm.chat(
                [{"role": "user", "content": "Why do I like Coca-Cola?"}],
                temperature_override=0.7,
                seed=101,
            )
        options = provider_chat.call_args.kwargs["options"]
        self.assertEqual(
            provider_chat.call_args.kwargs["context"],
            settings.get("models.writer.context_tokens"),
        )
        self.assertEqual(
            provider_chat.call_args.kwargs["keep_alive"],
            settings.get("models.writer.keep_alive"),
        )
        self.assertEqual(options["temperature"], 0.7)
        self.assertEqual(options["seed"], 101)
        self.assertEqual(options["repeat_penalty"], 1.1)
        self.assertEqual(options["num_predict"], -1)

    def test_retries_once_with_targeted_sentence_correction(self):
        responses = [
            "First sentence.",
            "First sentence. Second sentence.",
        ]
        with patch("llm._provider.chat", side_effect=responses) as provider_chat:
            reply = llm.chat([{"role": "user", "content": "Answer in exactly two sentences."}])

        self.assertEqual(reply, "First sentence. Second sentence.")
        self.assertEqual(provider_chat.call_count, 2)
        self.assertEqual(provider_chat.call_args_list[0].kwargs["model"], llm.CHAT_MODEL)
        retry_messages = provider_chat.call_args_list[1].args[0]
        self.assertIn("exactly 2 sentences", retry_messages[-1]["content"])

    def test_repairs_excess_sentences_without_another_writer_call(self):
        with patch(
            "llm._provider.chat",
            return_value="First sentence. Second sentence. Third sentence.",
        ) as provider_chat:
            reply = llm.chat([
                {"role": "user", "content": "Answer in exactly two sentences."},
            ])

        self.assertEqual(reply, "First sentence. Second sentence.")
        provider_chat.assert_called_once()

    def test_repairs_email_greeting_and_signoff_without_retry(self):
        plan = normalize_plan(
            {"intent": "write_email"},
            "Write a two-sentence email requesting Friday off.",
        )
        draft = "Subject: Request for Friday Off\n\nI need Friday off. Please let me know."
        repaired = repair_reply(draft, plan, validate_reply(draft, plan))

        self.assertEqual(validate_reply(repaired, plan), [])
        self.assertIn("Dear [Recipient's Name]", repaired)
        self.assertIn("Best regards,", repaired)

    def test_tries_two_candidates_only_for_complex_requests(self):
        with patch("llm._provider.chat", return_value="A concise answer.") as provider_chat:
            reply = llm.chat(
                [{"role": "user", "content": "Explain this briefly."}],
                plan={"complex": True},
            )
        self.assertEqual(reply, "A concise answer.")
        self.assertEqual(provider_chat.call_count, 2)

    def test_never_returns_a_repeated_fake_action_claim(self):
        with patch("llm._provider.chat", return_value="I saved the document.") as provider_chat:
            reply = llm.chat([{"role": "user", "content": "Tell me it is done."}])
        provider_chat.assert_called_once()
        self.assertNotIn("saved the document", reply.lower())

    def test_file_access_request_is_blocked_without_model_call(self):
        with patch("llm._provider.chat") as provider_chat:
            reply = llm.chat([{
                "role": "user",
                "content": "Open my resume on the desktop and tell me what it says.",
            }])
        provider_chat.assert_not_called()
        self.assertIn("paste", reply.lower())


class RouterPlanTests(unittest.TestCase):
    def test_quick_routes_known_apps_and_small_talk_without_model_calls(self):
        cases = [
            ("please open Word", "open_app", {"name": "word"}),
            ("could you launch the Microsoft Excel app please?", "open_app", {"name": "excel"}),
            ("run calc", "open_app", {"name": "calculator"}),
            ("take me to https://example.com", "open_url", {"url": "https://example.com"}),
            ("Hey, how's it going?", "chat", {}),
        ]
        for user_text, expected_tool, expected_args in cases:
            with self.subTest(user_text=user_text):
                with patch("router.llm.chat") as model:
                    decision = router.route(user_text)
                self.assertEqual(decision["tool"], expected_tool)
                self.assertEqual(decision["args"], expected_args)
                model.assert_not_called()

    def test_model_cannot_open_an_unrequested_app_or_file_as_a_url(self):
        app_response = json.dumps({
            "tool": "open_app",
            "args": {"name": "word"},
            "plan": {"intent": "open_app"},
        })
        with patch("router.llm.chat", return_value=app_response):
            decision = router.route("How do I write a letter in Word?")
        self.assertEqual(decision["tool"], "chat")
        self.assertEqual(decision["plan"], normalize_plan({}, "How do I write a letter in Word?"))

        file_response = json.dumps({
            "tool": "open_url",
            "args": {"url": "resume.docx"},
        })
        with patch("router.llm.chat", return_value=file_response):
            decision = router.route("Open resume.docx")
        self.assertEqual(decision["tool"], "chat")

    def test_quick_route_does_not_treat_document_names_as_urls(self):
        self.assertIsNone(router.quick_route("Open resume.docx"))

    def test_extracts_and_normalizes_compact_json_plan(self):
        response = json.dumps({
            "tool": "chat",
            "args": {},
            "plan": {
                "intent": "write_email",
                "constraints": {"max_sentences": 8, "tone": "casual"},
                "needs_facts": False,
                "risky": False,
                "complex": False,
            },
        })
        with patch("router.llm.chat", return_value=response):
            decision = router.route("Write a professional two-sentence email.")
        self.assertEqual(decision["tool"], "chat")
        self.assertEqual(decision["plan"]["constraints"]["exact_sentences"], 2)
        self.assertEqual(decision["plan"]["constraints"]["tone"], "professional")
        self.assertTrue(decision["plan"]["constraints"]["email"])

    def test_untrusted_url_for_factual_question_falls_back_to_research_plan(self):
        response = json.dumps({
            "tool": "open_url",
            "args": {"url": "https://www.worldometers.info/world-population/tokyo-population/"},
        })
        with patch("router.llm.chat", return_value=response):
            decision = router.route("What is the current population estimate of Tokyo?")
        self.assertEqual(decision["tool"], "chat")
        self.assertTrue(decision["plan"]["needs_facts"])

    def test_fixed_router_cases_cover_factual_cues_and_false_positives(self):
        cases = [
            ("Hey, do you know who's the CEO of Nvidia?", True, "chat"),
            ("Who is the current president of France?", True, "chat"),
            ("Any idea what the price of eggs is?", True, "chat"),
            ("How much does a gallon of gas cost?", True, "chat"),
            ("What's the final score of last night's game?", True, "chat"),
            ("Who won the match last night?", True, "chat"),
            ("When did the Apollo 11 mission land?", True, "chat"),
            ("What date was the company founded?", True, "chat"),
            ("What's the population of Lagos?", True, "chat"),
            ("Do you know if it will rain in Seattle today?", True, "chat"),
            ("Any news on the latest iPhone release?", True, "chat"),
            ("What's the exchange rate from USD to EUR?", True, "chat"),
            ("Who is the prime minister of Canada?", True, "chat"),
            ("Could you check how many people attended the 2024 concert?", True, "chat"),
            ("What's the weather in Miami and open my notes?", True, "chat"),
            ("What's the latest I can submit this?", False, "chat"),
            ("What's the latest joke you know?", False, "chat"),
            ("Write an email asking what time the meeting is.", False, "chat"),
            ("What should I cook tonight?", False, "chat"),
            ("Could you open YouTube?", False, "open_url"),
        ]
        for user_text, needs_facts, tool in cases:
            data = {
                "tool": tool,
                "args": {"url": "youtube.com"} if tool == "open_url" else {},
                "plan": {"needs_facts": False},
            }
            with self.subTest(user_text=user_text):
                with patch("router.llm.chat", return_value=json.dumps(data)):
                    decision = router.route(user_text)
                self.assertEqual(decision["tool"], tool)
                self.assertEqual(
                    decision.get("plan", {}).get("needs_facts", False),
                    needs_facts,
                )


class WebResearchTests(unittest.TestCase):
    def setUp(self):
        self.question = "What is the current population estimate of Tokyo?"
        self.results = [
            {
                "title": "Tokyo population estimates",
                "href": "https://example.net/tokyo-population",
                "body": "Tokyo population estimate is 14,178,000 as of 2024.",
            },
            {
                "title": "Official Tokyo population statistics",
                "href": "https://statistics.tokyo.gov.jp/population",
                "body": "Tokyo population estimate is 14,178,000 as of 2024.",
            },
        ]

    def test_prefers_official_sources_and_instructs_about_conflicts(self):
        messages = []
        received_plans = []

        def fake_chat(prompt, plan=None):
            messages.append(prompt)
            received_plans.append(plan)
            return "Tokyo's population estimate is 14,178,000 [1]."

        with patch("web_research.search", return_value=self.results):
            with patch("web_research.read_page", return_value="Tokyo population estimate is 14,178,000 as of 2024."):
                with patch("web_research.llm.chat", side_effect=fake_chat):
                    answer = web_research.research(self.question, status=lambda _: None)
        prompt = messages[0][0]["content"]
        self.assertEqual(
            [message["role"] for message in messages[0]],
            ["system", "user"],
        )
        self.assertEqual(messages[0][1]["content"], self.question)
        self.assertEqual(received_plans, [None])
        self.assertLess(prompt.index("statistics.tokyo.gov.jp"), prompt.index("example.net"))
        self.assertIn("if credible sources disagree", prompt)
        self.assertIn("[1] https://statistics.tokyo.gov.jp/population", answer)

    def test_retries_unsupported_figures_and_returns_only_grounded_answer(self):
        responses = [
            "Tokyo has about 15 million people [1].",
            "Tokyo's population estimate is 14,178,000 [1].",
        ]
        with patch("web_research.search", return_value=self.results):
            with patch("web_research.read_page", return_value="Tokyo population estimate is 14,178,000 as of 2024."):
                with patch("web_research.llm.chat", side_effect=responses) as chat:
                    answer = web_research.research(self.question, status=lambda _: None)
        self.assertEqual(chat.call_count, 2)
        self.assertIn("14,178,000 [1]", answer)
        self.assertNotIn("15 million", answer)

    def test_abstains_when_retry_still_contains_unsupported_figures(self):
        response = "Tokyo has about 15 million people [1]."
        with patch("web_research.search", return_value=self.results):
            with patch("web_research.read_page", return_value="Tokyo population estimate is 14,178,000 as of 2024."):
                with patch("web_research.llm.chat", return_value=response):
                    answer = web_research.research(self.question, status=lambda _: None)
        self.assertTrue(answer.startswith(web_research.NO_RELIABLE_ANSWER))

    def test_requires_acknowledgement_when_sources_report_different_figures(self):
        results = [
            {
                "title": "Tokyo population estimates",
                "href": "https://statistics.tokyo.gov.jp/population",
                "body": "Tokyo population estimate is 14,178,000 as of 2024.",
            },
            {
                "title": "Tokyo population figures",
                "href": "https://example.net/tokyo-population",
                "body": "Tokyo population estimate is 14,200,000 as of 2024.",
            },
        ]
        responses = [
            "Tokyo's population is 14,178,000 [1].",
            "The sources disagree: [1] reports 14,178,000, while [2] reports 14,200,000.",
        ]
        with patch("web_research.search", return_value=results):
            with patch(
                "web_research.read_page",
                side_effect=[
                    "Tokyo population estimate is 14,178,000 as of 2024.",
                    "Tokyo population estimate is 14,200,000 as of 2024.",
                ],
            ):
                with patch("web_research.llm.chat", side_effect=responses) as chat:
                    answer = web_research.research(self.question, status=lambda _: None)
        self.assertEqual(chat.call_count, 2)
        self.assertIn("sources disagree", answer.lower())
        self.assertIn("[1]", answer)
        self.assertIn("[2]", answer)

    def test_does_not_call_model_when_search_results_are_irrelevant(self):
        irrelevant = [{
            "title": "Easy recipes for dinner",
            "href": "https://example.net/recipes",
            "body": "Simple dinner ideas with vegetables and pasta.",
        }]
        with patch("web_research.search", return_value=irrelevant):
            with patch("web_research.llm.chat") as chat:
                answer = web_research.research(
                    "Who is the current CEO of Acme?",
                    status=lambda _: None,
                )
        self.assertEqual(answer, web_research.NO_RELIABLE_ANSWER)
        chat.assert_not_called()

    def test_treats_provider_no_results_exception_as_abstention(self):
        with patch(
            "web_research.search",
            side_effect=web_research.DDGSException("No results found."),
        ):
            answer = web_research.research(self.question, status=lambda _: None)
        self.assertEqual(answer, web_research.NO_RELIABLE_ANSWER)

    def test_detects_unsupported_spelled_out_quantity(self):
        issues = web_research._answer_issues(
            "Tokyo has a population of fifteen million people [1].",
            [{
                "n": 1,
                "text": "Tokyo population estimate is 14,178,000 as of 2024.",
            }],
        )
        self.assertIn("unsupported_numbers", issues)


class AssistantResearchTests(unittest.TestCase):
    def test_fact_plan_uses_existing_web_research(self):
        question = "What is the latest news about electric cars?"
        plan = normalize_plan({"needs_facts": True}, question)
        decision = {"tool": "chat", "args": {}, "plan": plan}
        with patch("assistant.route", return_value=decision):
            with patch("web_research.research", return_value="Verified answer [1]") as research:
                reply = assistant.handle(question)
        self.assertEqual(reply, "Verified answer [1]")
        research.assert_called_once_with(question, status=print, plan=plan)

    def test_research_abstention_is_not_saved_in_conversation_history(self):
        question = "What is the best coding language in 2026?"
        plan = normalize_plan({"needs_facts": True}, question)
        decision = {"tool": "chat", "args": {}, "plan": plan}
        assistant.reset()
        with patch("assistant.route", return_value=decision):
            with patch(
                "web_research.research",
                return_value=web_research.NO_RELIABLE_ANSWER,
            ):
                reply = assistant.handle(question)
        self.assertEqual(reply, web_research.NO_RELIABLE_ANSWER)
        self.assertEqual(assistant.conversation.messages, [])
        assistant.reset()

    def test_identity_and_limitations_are_accurate_local_replies(self):
        cases = [
            ("what is your name", "I'm Jarvis"),
            ("What are you limitations?", "web search returns useful sources"),
        ]
        for question, expected in cases:
            with self.subTest(question=question):
                assistant.reset()
                with patch("assistant.route") as route:
                    with patch("assistant.llm.chat") as chat:
                        reply = assistant.handle(question)
                self.assertIn(expected, reply)
                route.assert_not_called()
                chat.assert_not_called()
        assistant.reset()


if __name__ == "__main__":
    unittest.main()

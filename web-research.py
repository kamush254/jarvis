from web_research import research


if __name__ == "__main__":
    question = input("Question: ").strip()
    print("\n" + research(question))

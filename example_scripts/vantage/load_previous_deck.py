from hamilton_venus import VantageClient

with VantageClient(auto_connect=False) as vantage:
    vantage.deck_load(previous=True)
    vantage.instrument_connect(initialize=False)
    print("Last-used deck layout loaded")

    carriers = vantage.get_added_carriers()
    print(f"Loaded carriers: {carriers}")

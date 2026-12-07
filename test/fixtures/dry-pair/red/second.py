def second(value):
    with open(value) as stream:
        text = stream.read().strip()
        values = [int(part) for part in text.split(",")]
        return dict(zip(values, map(str, values)))

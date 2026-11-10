# EffectShield for Smart Hospitals

This is an initial implementation that simulates one hospital isolation room and turns operator requests into device command proposals.

# To run the demo

```powershell
python main.py
python main.py --request "Set the temperature to 22 C"
python main.py --request "Run a ventilation diagnostic"
python main.py --scenario door-open --request "Run a ventilation diagnostic"
python main.py --dispatch-stubs --request "Run a ventilation diagnostic"
```

# How it works
- The seven simulated sensors measure temperature, relative humidity, CO₂, differential pressure, occupancy, door position, and illuminance. Each reading has a source ID and an observation tick. Advancing time updates CO₂ using a simple occupancy-dependent rule.
- The agent sends the request and current synthetic room snapshot to the OpenAI API. It uses structured outputs to constrain proposed commands to the simulator's supported names and argument types. The model is instructed to ask for clarification before proposing a diagnostic when the snapshot shows an open door.
- The JSON proposal carries the request, room ID, snapshot tick, decision status, rationale, and ordered commands. Proposals leave the room state untouched. The optional --dispatch-stubs flag routes the commands in order to placeholder functions in actions.py, passing the room ID and command arguments.
- Sensor values, device ranges, and diagnostic preconditions are assumptions for the course simulation.
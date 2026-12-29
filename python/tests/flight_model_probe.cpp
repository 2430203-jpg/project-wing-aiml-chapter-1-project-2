// Prints flight-model measurements as "name value" lines. Built and judged by test_flight_model.py.
#include "Drone/AeroFlightModel.h"

#include <cstdio>
#include <vector>

using namespace AeroFlight;

static void Report(const char* Name, double Value) { std::printf("%s %.9g\n", Name, Value); }

static void Fly(FQuadrotor& Q, const FVec& Velocity, FEnvironment Env, double Seconds, double YawRate = 0.0)
{
	FSetpoint S;
	S.VelocityMps = Velocity;
	S.YawRateRadS = YawRate;
	for (int I = 0; I < static_cast<int>(Seconds / 0.05 + 0.5); ++I) Q.Advance(S, Env, 0.05);
}

int main()
{
	const FEnvironment Calm;
	const FVec Start(0, 0, 100);
	const FAirframe Airframe;
	Report("mass", Airframe.MassKg);
	Report("rotor_radius", Airframe.RotorRadiusM);
	Report("drag_area_z", Airframe.DragAreaM2.Z);
	{
		FQuadrotor Q; Q.Reset(Start, 0); Q.bMotorsEnabled = false;
		Q.Airframe.DragAreaM2 = FVec();
		Fly(Q, FVec(), Calm, 1.0);
		Report("vacuum_fall_m", 100 - Q.Position.Z);
	}
	{
		FQuadrotor Q; Q.Reset(FVec(0, 0, 5000), 0); Q.bMotorsEnabled = false;
		Fly(Q, FVec(), Calm, 60);
		Report("terminal_speed", -Q.Velocity.Z);
	}
	{
		FQuadrotor Q; Q.Reset(Start, 0); Fly(Q, FVec(), Calm, 20);
		Report("hover_thrust_ratio", Q.ThrustN / (Q.Airframe.MassKg * Gravity));
		Report("hover_speed", Q.Velocity.Size());
		Report("hover_watts", Q.ElectricalWatts);
		FEnvironment High = Calm; High.AirDensityKgM3 = AirDensity(4000, 0);
		FQuadrotor H; H.Reset(Start, 0); Fly(H, FVec(), High, 20);
		Report("hover_watts_4000m", H.ElectricalWatts);
		Report("density_ratio_4000m", High.AirDensityKgM3 / 1.225);
		FEnvironment Low = Calm; Low.HeightAboveGroundM = 0.1;
		FQuadrotor G; G.Reset(Start, 0); Fly(G, FVec(), Low, 20);
		Report("ground_effect_rotor_ratio", G.RotorSpeed[0] / Q.RotorSpeed[0]);
	}
	for (double Speed : {5.0, 12.0, 15.0})
	{
		FQuadrotor Q; Q.Reset(Start, 0); Fly(Q, FVec(Speed, 0, 0), Calm, 30);
		char Name[32]; std::snprintf(Name, sizeof(Name), "cruise_%.0f", Speed);
		Report(Name, Q.Velocity.X);
		std::snprintf(Name, sizeof(Name), "watts_%.0f", Speed);
		Report(Name, Q.ElectricalWatts);
		Report("tilt_up_component", Q.Attitude.Rotate(FVec(0, 0, 1)).Z);
	}
	{
		FQuadrotor Q; Q.Reset(Start, 0); Fly(Q, FVec(60, 0, 0), Calm, 40);
		Report("top_speed", Q.Velocity.X);
		Report("top_speed_sink", -Q.Velocity.Z);
	}
	{
		// Step response from hover: reaching speed takes time, and overshoot is bounded.
		FQuadrotor Q; Q.Reset(Start, 0); Fly(Q, FVec(), Calm, 5);
		double Peak = 0, Early = 0;
		for (int I = 0; I < 200; ++I)
		{
			Fly(Q, FVec(10, 0, 0), Calm, 0.05);
			if (I == 1) Early = Q.Velocity.X;
			Peak = std::max(Peak, Q.Velocity.X);
		}
		Report("step_after_100ms", Early);
		Report("step_peak", Peak);
	}
	{
		FQuadrotor Q; Q.Reset(Start, 0); Fly(Q, FVec(0, 0, 6), Calm, 10);
		Report("climb", Q.Velocity.Z); Report("climb_watts", Q.ElectricalWatts);
		Fly(Q, FVec(0, 0, -20), Calm, 10); Report("descent", Q.Velocity.Z);
		Fly(Q, FVec(), Calm, 10, 0.5); Report("yaw_after_10s", std::remainder(Q.Attitude.Yaw() - 5.0, 2 * Pi));
	}
	{
		// Turning while moving: a world-frame velocity must not depend on heading.
		FQuadrotor Q; Q.Reset(Start, 2.0); Fly(Q, FVec(3, -4, 0), Calm, 20, 0.7);
		Report("turning_vx", Q.Velocity.X); Report("turning_vy", Q.Velocity.Y);
	}
	{
		FEnvironment Windy = Calm; Windy.WindSpeedAt10M = 8;
		FQuadrotor Q;
		double Sum = 0, Sq = 0, W = 0, WSq = 0, Drift = 0; const int N = 400000;
		for (int I = 0; I < N; ++I)
		{
			if (I % 40000 == 0) { Q.Reset(Start, 0); Q.Wind.Reset(7 + I, 0); Fly(Q, FVec(), Windy, 60); }
			Fly(Q, FVec(), Windy, 0.05);
			Sum += Q.WindVelocity.X; Sq += Q.WindVelocity.X * Q.WindVelocity.X;
			W += Q.WindVelocity.Z; WSq += Q.WindVelocity.Z * Q.WindVelocity.Z;
			Drift = std::max(Drift, Q.Velocity.Size());
		}
		Report("wind_mean", Sum / N); Report("wind_mean_expected", FWind::MeanSpeed(8, 100));
		Report("wind_sigma_u", std::sqrt(Sq / N - Sum / N * Sum / N));
		Report("wind_sigma_w", std::sqrt(WSq / N - W / N * W / N));
		Report("gust_speed_error_max", Drift);
	}
	{
		// No autopilot opposition: a dead airframe is carried along by the wind.
		FEnvironment Windy = Calm; Windy.WindSpeedAt10M = 8;
		FQuadrotor Q; Q.Reset(FVec(0, 0, 3000), 0); Q.bMotorsEnabled = false;
		Fly(Q, FVec(), Windy, 5); Report("dead_wind_push", Q.Velocity.X);
	}
	{
		FEnvironment Pad = Calm; Pad.bHasFloor = true; Pad.HeightAboveGroundM = 0.1;
		FQuadrotor Q; Q.Reset(FVec(), 0); Fly(Q, FVec(0, 0, -3), Pad, 5);
		Report("pad_height", Q.Position.Z); Report("pad_on_floor", Q.bOnFloor);
		Fly(Q, FVec(0, 0, 2), Pad, 5); Report("takeoff_height", Q.Position.Z);
		Q.bMotorsEnabled = false; Fly(Q, FVec(), Pad, 10);
		Report("dropped_height", Q.Position.Z); Report("dropped_speed", Q.Velocity.Size());
	}
	{
		// Perturbed plant with the nominal autopilot, over many seeds: must stay upright and track.
		double Worst = 0, LeastUpright = 1;
		for (int Seed = 0; Seed < 200; ++Seed)
		{
			FRandom R(Seed); FQuadrotor Q; Q.Reset(Start, R.Range(-Pi, Pi));
			Q.Airframe.MassKg *= R.Range(0.92, 1.08);
			Q.Airframe.ThrustCoefficient *= R.Range(0.95, 1.05);
			Q.Airframe.DragAreaM2 = Q.Airframe.DragAreaM2 * R.Range(0.8, 1.2);
			FEnvironment E = Calm; E.AirDensityKgM3 = 1.0; E.WindSpeedAt10M = R.Range(0, 8); E.SupplyFraction = 0.9;
			Q.Wind.Reset(Seed, R.Range(-Pi, Pi));
			for (int I = 0; I < 60; ++I)
			{
				const double Yaw = R.Range(-Pi, Pi), Speed = R.Range(0, 30);
				Fly(Q, FVec(Speed * std::cos(Yaw), Speed * std::sin(Yaw), R.Range(-15, 15)), E, 0.1, R.Range(-2, 2));
				LeastUpright = std::min(LeastUpright, Q.Attitude.Rotate(FVec(0, 0, 1)).Z);
			}
			Fly(Q, FVec(), E, 15);
			Worst = std::max(Worst, Q.Velocity.Size());
		}
		Report("random_worst_settle", Worst); Report("random_least_upright", LeastUpright);
	}
	{
		double Hash[2];
		for (double& H : Hash)
		{
			FEnvironment E = Calm; E.WindSpeedAt10M = 6;
			FQuadrotor Q; Q.Reset(Start, 0); Q.Wind.Reset(99, 1); Fly(Q, FVec(4, 1, 1), E, 20);
			H = Q.Position.X + 3 * Q.Position.Y + 7 * Q.Position.Z;
		}
		Report("replay_difference", Hash[0] - Hash[1]);
	}
	{
		FQuadrotor Q; Q.Velocity = FVec(3, 0, -4);
		Report("impact_speed", Q.ResolveContact(FVec(0, 0, 1)));
		Report("after_impact_vz", Q.Velocity.Z); Report("after_impact_vx", Q.Velocity.X);
	}
	return 0;
}

// Copyright AeroSentinel. All Rights Reserved.

#pragma once

// Quadrotor flight dynamics, autopilot and wind. SI units, Z up, body X forward and Y right.
//
// Deliberately free of engine types: python/tests/test_flight_model.py compiles this header with a
// plain C++ compiler and checks it against closed-form physics. Keep it that way.
//
// Modelled: rigid-body translation and rotation, first-order motor response, rotor thrust falling off
// with axial inflow, momentum-theory power, body and rotor drag, ground effect, air density, battery
// voltage sag, a mean wind profile and Dryden turbulence.
// Not modelled: blade flapping, vortex ring state, rotor-rotor interference, icing, terrain-induced wind.

#include "Drone/AeroAirframeData.h"

#include <algorithm>
#include <cmath>
#include <cstdint>

namespace AeroFlight
{
	constexpr double Gravity = 9.80665;
	constexpr double Pi = 3.14159265358979323846;

	struct FVec
	{
		double X = 0.0, Y = 0.0, Z = 0.0;

		FVec() {}
		FVec(double InX, double InY, double InZ) : X(InX), Y(InY), Z(InZ) {}
		FVec operator+(const FVec& B) const { return FVec(X + B.X, Y + B.Y, Z + B.Z); }
		FVec operator-(const FVec& B) const { return FVec(X - B.X, Y - B.Y, Z - B.Z); }
		FVec operator*(double S) const { return FVec(X * S, Y * S, Z * S); }
		double Dot(const FVec& B) const { return X * B.X + Y * B.Y + Z * B.Z; }
		FVec Cross(const FVec& B) const { return FVec(Y * B.Z - Z * B.Y, Z * B.X - X * B.Z, X * B.Y - Y * B.X); }
		double Size() const { return std::sqrt(Dot(*this)); }
		double Size2D() const { return std::sqrt(X * X + Y * Y); }
	};

	inline double Clamp(double Value, double Low, double High) { return std::max(Low, std::min(High, Value)); }

	/** Unit quaternion taking body vectors to world vectors. Component order matches FQuat. */
	struct FRot
	{
		double X = 0.0, Y = 0.0, Z = 0.0, W = 1.0;

		static FRot FromYaw(double Radians)
		{
			FRot Q;
			Q.Z = std::sin(Radians * 0.5);
			Q.W = std::cos(Radians * 0.5);
			return Q;
		}
		FVec Rotate(const FVec& V) const
		{
			const FVec U(X, Y, Z);
			const FVec T = U.Cross(V) * 2.0;
			return V + T * W + U.Cross(T);
		}
		FVec Unrotate(const FVec& V) const
		{
			FRot C = *this;
			C.X = -X; C.Y = -Y; C.Z = -Z;
			return C.Rotate(V);
		}
		double Yaw() const { return std::atan2(2.0 * (W * Z + X * Y), 1.0 - 2.0 * (Y * Y + Z * Z)); }

		/** Exact rotation by a constant body rate over Dt. */
		void Integrate(const FVec& BodyRate, double Dt)
		{
			const double Angle = BodyRate.Size() * Dt;
			if (Angle < 1e-12) return;
			const double S = std::sin(Angle * 0.5) / (Angle / Dt);
			const double Dx = BodyRate.X * S, Dy = BodyRate.Y * S, Dz = BodyRate.Z * S, Dw = std::cos(Angle * 0.5);
			FRot R;
			R.W = W * Dw - X * Dx - Y * Dy - Z * Dz;
			R.X = W * Dx + X * Dw + Y * Dz - Z * Dy;
			R.Y = W * Dy - X * Dz + Y * Dw + Z * Dx;
			R.Z = W * Dz + X * Dy - Y * Dx + Z * Dw;
			const double N = std::sqrt(R.X * R.X + R.Y * R.Y + R.Z * R.Z + R.W * R.W);
			X = R.X / N; Y = R.Y / N; Z = R.Z / N; W = R.W / N;
		}
	};

	/** SplitMix64. Own generator so a seed replays identically on every platform. */
	class FRandom
	{
	public:
		explicit FRandom(uint64_t Seed = 0) : State(Seed) {}
		double Uniform()
		{
			State += 0x9E3779B97F4A7C15ULL;
			uint64_t Z = State;
			Z = (Z ^ (Z >> 30)) * 0xBF58476D1CE4E5B9ULL;
			Z = (Z ^ (Z >> 27)) * 0x94D049BB133111EBULL;
			return static_cast<double>((Z ^ (Z >> 31)) >> 11) / 9007199254740992.0;
		}
		double Range(double Low, double High) { return Low + (High - Low) * Uniform(); }
		double Normal()
		{
			const double Radius = std::sqrt(-2.0 * std::log(std::max(Uniform(), 1e-300)));
			return Radius * std::cos(2.0 * Pi * Uniform());
		}
	private:
		uint64_t State;
	};

	/** Dry air density at a geometric altitude, using the measured temperature at that altitude. */
	inline double AirDensity(double AltitudeM, double TemperatureC)
	{
		const double Pressure = 101325.0 * std::pow(1.0 - 2.25577e-5 * Clamp(AltitudeM, -500.0, 11000.0), 5.25588);
		return Pressure / (287.05 * (Clamp(TemperatureC, -60.0, 60.0) + 273.15));
	}

	/**
	 * The survey quadrotor. Mass, inertia, drag area and rotor geometry are computed from the Blender
	 * model (AeroAirframeData.h); motor and propeller coefficients are plausible, not measured.
	 */
	struct FAirframe
	{
		double MassKg = AeroAirframeData::MassKg;
		FVec InertiaKgM2 = FVec(AeroAirframeData::InertiaKgM2[0], AeroAirframeData::InertiaKgM2[1], AeroAirframeData::InertiaKgM2[2]);
		double RotorOffsetM = AeroAirframeData::RotorOffsetM;		// rotor x and y offset from the centre of mass
		double RotorRadiusM = AeroAirframeData::RotorRadiusM;
		double ThrustCoefficient = 2.64e-5;	// N per (rad/s)^2 at 1.225 kg/m3, static
		double TorquePerThrustM = 0.016;
		double MaxRotorSpeed = 800.0;		// rad/s at full pack voltage
		double MotorTimeConstantS = 0.04;
		double ZeroThrustAdvanceM = 0.030;	// axial speed at which thrust vanishes, per rad/s
		FVec DragAreaM2 = FVec(AeroAirframeData::DragAreaM2[0], AeroAirframeData::DragAreaM2[1], AeroAirframeData::DragAreaM2[2]);
		double RotorDragNPerMps = 0.15;		// in-plane rotor drag, linear in airspeed
		double PropulsiveEfficiency = 0.65;	// momentum-theory power over electrical power
		double AvionicsWatts = 10.0;
		double MaxTiltRad = 35.0 * Pi / 180.0;
		double MaxClimbMps = 6.0;
		double MaxDescentMps = 4.0;
	};

	/**
	 * Mean wind plus gusts. The mean follows a 1/7-style power law from its 10 m reference value; gusts
	 * use the MIL-F-8785C low-altitude Dryden intensities and length scales, as first-order processes.
	 */
	class FWind
	{
	public:
		void Reset(uint64_t Seed, double InDirectionRad)
		{
			Random = FRandom(Seed);
			DirectionRad = InDirectionRad;
			Gust = FVec();
		}
		static double MeanSpeed(double SpeedAt10M, double HeightM)
		{
			return std::max(SpeedAt10M, 0.0) * std::pow(Clamp(HeightM, 2.0, 300.0) / 10.0, 0.143);
		}
		/** DirectionRad is where the air is going, measured from world X towards Y. */
		FVec Sample(double SpeedAt10M, double HeightM, double Airspeed, double Dt)
		{
			const double Feet = Clamp(HeightM * 3.28084, 10.0, 1000.0);
			const double Shape = 0.177 + 0.000823 * Feet;
			const double SigmaW = 0.1 * std::max(SpeedAt10M, 0.0);
			const double SigmaU = SigmaW / std::pow(Shape, 0.4);
			const double LengthU = Feet / std::pow(Shape, 1.2) / 3.28084;
			const double LengthW = Feet / 3.28084;
			const double Speed = std::max(Airspeed, 1.0);
			Advance(Gust.X, SigmaU, LengthU, Speed, Dt);
			Advance(Gust.Y, SigmaU, LengthU, Speed, Dt);
			Advance(Gust.Z, SigmaW, LengthW, Speed, Dt);
			const double Mean = MeanSpeed(SpeedAt10M, HeightM);
			const double C = std::cos(DirectionRad), S = std::sin(DirectionRad);
			return FVec(C * (Mean + Gust.X) - S * Gust.Y, S * (Mean + Gust.X) + C * Gust.Y, Gust.Z);
		}
	private:
		void Advance(double& Value, double Sigma, double Length, double Speed, double Dt)
		{
			const double Keep = std::exp(-Speed * Dt / Length);
			Value = Value * Keep + Sigma * std::sqrt(1.0 - Keep * Keep) * Random.Normal();
		}
		FRandom Random;
		double DirectionRad = 0.0;
		FVec Gust;
	};

	/** What the surroundings impose on the airframe during one advance. */
	struct FEnvironment
	{
		double AirDensityKgM3 = 1.225;
		double WindSpeedAt10M = 0.0;
		double HeightAboveGroundM = 100.0;
		double SupplyFraction = 1.0;	// available over full pack voltage; 0 stops the motors
		bool bHasFloor = false;			// a flat landing surface under the airframe
		double FloorZ = 0.0;
	};

	struct FSetpoint
	{
		FVec VelocityMps;				// world frame
		double YawRateRadS = 0.0;
	};

	class FQuadrotor
	{
	public:
		static constexpr double SubstepS = 0.0025;

		/** Rotor order: front right, front left, rear right, rear left. */
		static double RotorX(int Index) { return Index < 2 ? 1.0 : -1.0; }
		static double RotorY(int Index) { return (Index == 0 || Index == 2) ? 1.0 : -1.0; }
		/** Sign of the reaction torque on the airframe about Z. The rotor itself turns the other way. */
		static double RotorSpin(int Index) { return (Index == 0 || Index == 3) ? 1.0 : -1.0; }

		FAirframe Airframe;				// true plant; an episode may perturb it
		FAirframe Nominal;				// what the autopilot believes
		FWind Wind;

		FVec Position, Velocity, BodyRate, WindVelocity;
		FRot Attitude;
		double RotorSpeed[4] = {0.0, 0.0, 0.0, 0.0};
		double ElectricalWatts = 0.0;	// mean over the last advance
		double ThrustN = 0.0;
		bool bOnFloor = false;
		bool bMotorsEnabled = true;

		void Reset(const FVec& InPosition, double YawRad)
		{
			Position = InPosition;
			Velocity = BodyRate = WindVelocity = VelocityIntegral = FVec();
			Attitude = FRot::FromYaw(YawRad);
			YawTarget = YawRad;
			for (double& Speed : RotorSpeed) Speed = 0.0;
			ElectricalWatts = ThrustN = 0.0;
			bOnFloor = false;
			bMotorsEnabled = true;
		}

		void Advance(const FSetpoint& Setpoint, const FEnvironment& Env, double Duration)
		{
			const int Steps = std::max(1, static_cast<int>(std::ceil(Duration / SubstepS - 1e-9)));
			const double Dt = Duration / Steps;
			double EnergyJ = 0.0;
			for (int Index = 0; Index < Steps; ++Index)
			{
				Substep(Setpoint, Env, Dt);
				EnergyJ += InstantWatts * Dt;
			}
			ElectricalWatts = EnergyJ / Duration;
		}

		/**
		 * Remove motion into a surface. Returns the closing speed, so the caller can judge the impact.
		 * Tangential speed is reduced by Coulomb friction from the normal impulse.
		 */
		double ResolveContact(const FVec& Normal, double Restitution = 0.2, double Friction = 0.5)
		{
			const double Closing = -Velocity.Dot(Normal);
			if (Closing <= 0.0) return 0.0;
			FVec Tangent = Velocity + Normal * Closing;
			const double Slip = Tangent.Size();
			const double Lost = Friction * Closing * (1.0 + Restitution);
			Tangent = Slip > Lost ? Tangent * (1.0 - Lost / Slip) : FVec();
			Velocity = Tangent + Normal * (Closing * Restitution);
			return Closing;
		}

	private:
		FVec VelocityIntegral;
		double YawTarget = 0.0;
		double InstantWatts = 0.0;

		static double InflowFactor(const FAirframe& A, double AxialSpeed, double Omega)
		{
			return Omega > 1.0 ? Clamp(1.0 - AxialSpeed / (A.ZeroThrustAdvanceM * Omega), 0.0, 1.3) : 0.0;
		}

		/** Cheeseman-Bennett, limited to the height range it was fitted for. */
		static double GroundEffect(const FAirframe& A, double HeightM)
		{
			const double Ratio = A.RotorRadiusM / (4.0 * std::max(HeightM, 0.5 * A.RotorRadiusM));
			return 1.0 / (1.0 - Ratio * Ratio);
		}

		void Substep(const FSetpoint& Setpoint, const FEnvironment& Env, double Dt)
		{
			const FVec Up = Attitude.Rotate(FVec(0, 0, 1));
			WindVelocity = Wind.Sample(Env.WindSpeedAt10M, Env.HeightAboveGroundM, (Velocity - WindVelocity).Size(), Dt);
			const FVec Air = Velocity - WindVelocity;
			const double Axial = Air.Dot(Up);
			const double Density = Env.AirDensityKgM3;
			const double Supply = bMotorsEnabled ? Clamp(Env.SupplyFraction, 0.0, 1.0) : 0.0;

			double Command[4] = {0.0, 0.0, 0.0, 0.0};
			if (Supply > 0.0) Control(Setpoint, Env, Up, Axial, Supply, Dt, Command);

			// Rotors.
			const double Spool = 1.0 - std::exp(-Dt / Airframe.MotorTimeConstantS);
			const double Boost = GroundEffect(Airframe, Env.HeightAboveGroundM);
			double Total = 0.0;
			FVec Torque;
			for (int Index = 0; Index < 4; ++Index)
			{
				RotorSpeed[Index] += (Command[Index] - RotorSpeed[Index]) * Spool;
				const double Omega = RotorSpeed[Index];
				const double Thrust = Airframe.ThrustCoefficient * (Density / 1.225) * Omega * Omega
					* InflowFactor(Airframe, Axial, Omega) * Boost;
				Total += Thrust;
				Torque.X += RotorY(Index) * Airframe.RotorOffsetM * Thrust;
				Torque.Y -= RotorX(Index) * Airframe.RotorOffsetM * Thrust;
				Torque.Z += RotorSpin(Index) * Airframe.TorquePerThrustM * Thrust;
			}
			ThrustN = Total;

			// Airframe drag in body axes: quadratic on the body, linear in the rotor plane.
			const FVec AirBody = Attitude.Unrotate(Air);
			const double Q = 0.5 * Density * AirBody.Size();
			const double Spin = Total / (Airframe.MassKg * Gravity);
			const FVec DragBody(
				-Q * Airframe.DragAreaM2.X * AirBody.X - Airframe.RotorDragNPerMps * Spin * AirBody.X,
				-Q * Airframe.DragAreaM2.Y * AirBody.Y - Airframe.RotorDragNPerMps * Spin * AirBody.Y,
				-Q * Airframe.DragAreaM2.Z * AirBody.Z);

			const FVec Acceleration = (Up * Total + Attitude.Rotate(DragBody)) * (1.0 / Airframe.MassKg) - FVec(0, 0, Gravity);
			const FVec Before = Velocity;
			Velocity = Velocity + Acceleration * Dt;
			Position = Position + (Before + Velocity) * (0.5 * Dt);

			const FVec& I = Airframe.InertiaKgM2;
			const FVec Momentum(I.X * BodyRate.X, I.Y * BodyRate.Y, I.Z * BodyRate.Z);
			const FVec Net = Torque - BodyRate.Cross(Momentum) - BodyRate * 0.01;
			BodyRate = BodyRate + FVec(Net.X / I.X, Net.Y / I.Y, Net.Z / I.Z) * Dt;
			Attitude.Integrate(BodyRate, Dt);

			UpdatePower(Total, Axial, Air.Size(), Density);
			ApplyFloor(Env);
		}

		/** Velocity -> attitude -> body rate -> rotor speeds, with vertical thrust taking priority. */
		void Control(const FSetpoint& Setpoint, const FEnvironment& Env, const FVec& Up, double Axial,
			double Supply, double Dt, double (&Command)[4])
		{
			const FAirframe& N = Nominal;
			const double DensityRatio = Env.AirDensityKgM3 / 1.225;
			const double MaxOmega = N.MaxRotorSpeed * Supply;
			const double MaxRotorThrust = std::max(1e-3,
				N.ThrustCoefficient * DensityRatio * MaxOmega * MaxOmega * InflowFactor(N, Axial, MaxOmega));
			const double MaxAcceleration = 0.9 * 4.0 * MaxRotorThrust / N.MassKg;

			FVec Target = Setpoint.VelocityMps;
			Target.Z = Clamp(Target.Z, -N.MaxDescentMps, N.MaxClimbMps);
			const FVec Error = Target - Velocity;
			const FVec Raw(1.6 * Error.X + VelocityIntegral.X, 1.6 * Error.Y + VelocityIntegral.Y,
				4.0 * Error.Z + VelocityIntegral.Z);

			const double Vertical = Clamp(Raw.Z, -5.0, 6.0) + Gravity;
			const double Lift = Clamp(Vertical, 0.2 * Gravity, MaxAcceleration);
			const double Horizontal = std::min(Lift * std::tan(N.MaxTiltRad),
				std::sqrt(std::max(MaxAcceleration * MaxAcceleration - Lift * Lift, 0.25)));
			const double Wanted = Raw.Size2D();
			const double Scale = Wanted > Horizontal ? Horizontal / Wanted : 1.0;
			const FVec Specific(Raw.X * Scale, Raw.Y * Scale, Lift);

			// Integrate only while the demand is achievable and the airframe is free to move.
			if (!bOnFloor)
			{
				if (Scale >= 1.0)
				{
					VelocityIntegral.X = Clamp(VelocityIntegral.X + 0.6 * Error.X * Dt, -6.0, 6.0);
					VelocityIntegral.Y = Clamp(VelocityIntegral.Y + 0.6 * Error.Y * Dt, -6.0, 6.0);
				}
				if (Lift == Raw.Z + Gravity)
				{
					VelocityIntegral.Z = Clamp(VelocityIntegral.Z + 2.0 * Error.Z * Dt, -4.0, 4.0);
				}
			}

			const double Magnitude = Specific.Size();
			const FVec Desired = Specific * (1.0 / Magnitude);
			YawTarget += Setpoint.YawRateRadS * Dt;
			const double YawError = std::remainder(YawTarget - Attitude.Yaw(), 2.0 * Pi);
			const FVec TiltRate = Up.Cross(Desired) * 5.0;
			const FVec RateTarget = Attitude.Unrotate(TiltRate + FVec(0, 0, Setpoint.YawRateRadS + 2.0 * YawError));

			const FVec& I = N.InertiaKgM2;
			FVec Torque(I.X * 15.0 * (RateTarget.X - BodyRate.X), I.Y * 15.0 * (RateTarget.Y - BodyRate.Y),
				I.Z * 8.0 * (RateTarget.Z - BodyRate.Z));

			double Collective = Clamp(N.MassKg * Magnitude * std::max(Up.Dot(Desired), 0.1), 0.0, 4.0 * MaxRotorThrust) / 4.0;
			const double YawLimit = 4.0 * N.TorquePerThrustM * 0.25 * Collective;
			Torque.Z = Clamp(Torque.Z, -YawLimit, YawLimit);

			double Share[4];
			double Low = 0.0, High = 0.0;
			for (int Index = 0; Index < 4; ++Index)
			{
				Share[Index] = (RotorY(Index) * Torque.X - RotorX(Index) * Torque.Y) / (4.0 * N.RotorOffsetM)
					+ RotorSpin(Index) * Torque.Z / (4.0 * N.TorquePerThrustM);
				Low = std::min(Low, Share[Index]);
				High = std::max(High, Share[Index]);
			}
			// Attitude authority outranks collective thrust: shift the mean rather than clip a rotor.
			if (Collective + High > MaxRotorThrust) Collective = MaxRotorThrust - High;
			if (Collective + Low < 0.0) Collective = -Low;

			for (int Index = 0; Index < 4; ++Index)
			{
				const double Thrust = Clamp(Collective + Share[Index], 0.0, MaxRotorThrust);
				// Invert T = k w^2 (1 - Vax / (a w)) for w.
				const double K = N.ThrustCoefficient * DensityRatio;
				const double B = Axial / N.ZeroThrustAdvanceM;
				Command[Index] = Clamp(0.5 * (B + std::sqrt(std::max(B * B + 4.0 * Thrust / K, 0.0))), 0.0, MaxOmega);
			}
		}

		/** Glauert momentum theory: induced plus climb and parasitic power through the disc. */
		void UpdatePower(double Thrust, double Axial, double Airspeed, double Density)
		{
			InstantWatts = Airframe.AvionicsWatts;
			if (Thrust <= 1e-3) return;
			const double Area = 4.0 * Pi * Airframe.RotorRadiusM * Airframe.RotorRadiusM;
			const double Hover = std::sqrt(Thrust / (2.0 * Density * Area));
			const double InPlaneSq = std::max(Airspeed * Airspeed - Axial * Axial, 0.0);
			double Induced = Hover;
			for (int Index = 0; Index < 8; ++Index)
			{
				const double Through = Axial + Induced;
				Induced = 0.5 * (Induced + Hover * Hover / std::max(std::sqrt(InPlaneSq + Through * Through), 0.3 * Hover));
			}
			InstantWatts += std::max(Thrust * (Induced + Axial), 0.3 * Thrust * Hover) / Airframe.PropulsiveEfficiency;
		}

		void ApplyFloor(const FEnvironment& Env)
		{
			bOnFloor = Env.bHasFloor && Position.Z <= Env.FloorZ + 1e-4;
			if (!bOnFloor) return;
			Position.Z = Env.FloorZ;
			ResolveContact(FVec(0, 0, 1), 0.0, 0.8);
			if (Velocity.Z > 0.0 || ThrustN > Airframe.MassKg * Gravity) return;
			// Resting on the skids: static friction holds it level and still.
			Velocity = BodyRate = FVec();
			Attitude = FRot::FromYaw(Attitude.Yaw());
			YawTarget = Attitude.Yaw();
		}
	};
}

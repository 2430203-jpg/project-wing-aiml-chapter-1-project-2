
#include "AeroTcpServer.h"

#include "HAL/PlatformProcess.h"
#include "Sockets.h"
#include "SocketSubsystem.h"

FAeroTcpServer::FAeroTcpServer()
{
    ServerPort = 5555;
}

FAeroTcpServer::~FAeroTcpServer()
{
    StopServer();
}

bool FAeroTcpServer::StartServer(int32 Port)
{
    if (ListenSocket || WorkerThread)
    {
        return false;
    }

    ServerPort = Port;

    ISocketSubsystem* SocketSubsystem =
        ISocketSubsystem::Get(PLATFORM_SOCKETSUBSYSTEM);

    if (!SocketSubsystem)
    {
        UE_LOG(LogTemp, Error, TEXT("Socket subsystem unavailable."));
        return false;
    }

    ListenSocket = SocketSubsystem->CreateSocket(
        NAME_Stream, TEXT("AeroTcpListener"), false);

    if (!ListenSocket)
    {
        UE_LOG(LogTemp, Error, TEXT("Failed to create TCP socket."));
        return false;
    }

    TSharedRef<FInternetAddr> Address =
        SocketSubsystem->CreateInternetAddr();

    bool bValidAddress = false;
    Address->SetIp(TEXT("127.0.0.1"), bValidAddress);
    Address->SetPort(ServerPort);

    if (!bValidAddress)
    {
        StopServer();
        return false;
    }

    ListenSocket->SetReuseAddr(true);
    ListenSocket->SetNonBlocking(true);

    if (!ListenSocket->Bind(*Address) ||
        !ListenSocket->Listen(1))
    {
        UE_LOG(LogTemp, Error, TEXT("TCP bind/listen failed."));
        StopServer();
        return false;
    }

    bIsRunning = true;

    WorkerThread = FRunnableThread::Create(
        this, TEXT("AeroTcpWorker"));

    if (!WorkerThread)
    {
        UE_LOG(LogTemp, Error, TEXT("Failed to create TCP worker."));
        StopServer();
        return false;
    }

    UE_LOG(LogTemp, Log,
        TEXT("Aero TCP server listening on 127.0.0.1:%d"),
        ServerPort);

    return true;
}

uint32 FAeroTcpServer::Run()
{
    while (bIsRunning)
    {
        if (!ClientSocket)
        {
            bool bPending = false;

            if (ListenSocket &&
                ListenSocket->HasPendingConnection(bPending) &&
                bPending)
            {
                ClientSocket =
                    ListenSocket->Accept(TEXT("AeroTcpClient"));

                if (ClientSocket)
                {
                    ClientSocket->SetNonBlocking(true);

                    UE_LOG(LogTemp, Log,
                        TEXT("Python client connected."));
                }
            }
        }
        else
        {
            HandleClientConnection();
            SendPendingResponses();
        }

        FPlatformProcess::Sleep(0.01f);
    }

    return 0;
}

void FAeroTcpServer::HandleClientConnection()
{
    if (!ClientSocket)
    {
        return;
    }

    uint32 PendingDataSize = 0;

    while (ClientSocket->HasPendingData(PendingDataSize))
    {
        TArray<uint8> Data;
        Data.SetNumUninitialized(PendingDataSize);

        int32 BytesRead = 0;

        if (!ClientSocket->Recv(
            Data.GetData(), Data.Num(), BytesRead))
        {
            break;
        }

        if (BytesRead <= 0)
        {
            break;
        }

        ReceiveBuffer.Append(Data.GetData(), BytesRead);
        UE_LOG(LogTemp, Warning,
            TEXT("TCP received %d bytes from Python."),
            BytesRead);
    }

    int32 NewlineIndex = INDEX_NONE;

    while (ReceiveBuffer.Find(
        (uint8)'\n', NewlineIndex))
    {
        TArray<uint8> Message;
        Message.Append(ReceiveBuffer.GetData(), NewlineIndex);

        ReceiveBuffer.RemoveAt(
            0, NewlineIndex + 1, EAllowShrinking::No);

        if (Message.Num() > 0 &&
            Message.Last() == '\r')
        {
            Message.Pop();
        }

        FUTF8ToTCHAR Converted(
            reinterpret_cast<const ANSICHAR*>(Message.GetData()),
            Message.Num());

        FString Request(Converted.Length(), Converted.Get());

        {
            FScopeLock Lock(&RequestQueueMutex);
            PendingRequests.Add(Request);
        }

        UE_LOG(LogTemp, Log,
            TEXT("TCP request queued (%d bytes)."),
            Message.Num());
    }

    if (ClientSocket->GetConnectionState() ==
        ESocketConnectionState::SCS_ConnectionError)
    {
        UE_LOG(LogTemp, Warning,
            TEXT("Python client disconnected."));

        ClientSocket->Close();

        ISocketSubsystem::Get(PLATFORM_SOCKETSUBSYSTEM)
            ->DestroySocket(ClientSocket);

        ClientSocket = nullptr;
        ReceiveBuffer.Reset();
    }
}

bool FAeroTcpServer::GetNextRequest(FString& OutRequest)
{
    FScopeLock Lock(&RequestQueueMutex);

    if (PendingRequests.IsEmpty())
    {
        return false;
    }

    OutRequest = PendingRequests[0];
    PendingRequests.RemoveAt(0);

    return true;
}

void FAeroTcpServer::QueueResponse(const FString& Response)
{
    FScopeLock Lock(&ResponseQueueMutex);
    PendingResponses.Add(Response);
}

void FAeroTcpServer::SendPendingResponses()
{
    if (!ClientSocket)
    {
        return;
    }

    TArray<FString> Responses;

    {
        FScopeLock Lock(&ResponseQueueMutex);
        Responses = MoveTemp(PendingResponses);
        PendingResponses.Reset();
    }

    for (const FString& Response : Responses)
    {
        FTCHARToUTF8 Converted(*Response);

        int32 BytesSent = 0;

        const bool bSent = ClientSocket->Send(
            reinterpret_cast<const uint8*>(Converted.Get()),
            Converted.Length(),
            BytesSent);

        if (!bSent || BytesSent != Converted.Length())
        {
            UE_LOG(LogTemp, Warning,
                TEXT("Failed to send complete TCP response."));
            break;
        }
    }
}

void FAeroTcpServer::Stop()
{
    bIsRunning = false;
}

void FAeroTcpServer::StopServer()
{
    bIsRunning = false;

    if (WorkerThread)
    {
        WorkerThread->WaitForCompletion();
        delete WorkerThread;
        WorkerThread = nullptr;
    }

    ISocketSubsystem* SocketSubsystem =
        ISocketSubsystem::Get(PLATFORM_SOCKETSUBSYSTEM);

    if (ClientSocket)
    {
        ClientSocket->Close();

        if (SocketSubsystem)
        {
            SocketSubsystem->DestroySocket(ClientSocket);
        }

        ClientSocket = nullptr;
    }

    if (ListenSocket)
    {
        ListenSocket->Close();

        if (SocketSubsystem)
        {
            SocketSubsystem->DestroySocket(ListenSocket);
        }

        ListenSocket = nullptr;
    }

    ReceiveBuffer.Reset();
    PendingRequests.Reset();
    PendingResponses.Reset();

    UE_LOG(LogTemp, Log, TEXT("Aero TCP server stopped."));
}
